// Real browser, root login, real host sockets/maintenance fence/DB; no mocked HTTP.
const { createRequire } = require("node:module");
const path = require("node:path"), fs = require("node:fs"), assert = require("node:assert/strict");
const { chromium } = createRequire(path.resolve(__dirname, "../../apps/web/package.json"))("@playwright/test");
const origin=process.env.UPDATE_LAB_ALTERNATE_PORT==="32482"?"https://localhost:32482":"https://localhost:32481", args=process.argv.slice(2);
const scope=process.env.UPDATE_LAB_PROGRAM, thermal=process.env.UPDATE_LAB_CACHE;
const { rehearsalLogin } = require("./rehearsal-login.cjs");
const { startContinuity } = require("./program-continuity.cjs");
const crypto=require("node:crypto");
const mark=(role,rev)=>crypto.createHash("sha256").update(`reader:${role}:${rev}`).digest("hex");
const delay=ms=>new Promise(r=>setTimeout(r,ms));
function operator(...args){
 const lab=process.env.UPDATE_LAB_CONTAINER;
 assert.match(lab,/^cr-(?:update-lab-[0-9]+-[0-9]+|program-(?:e|final)-20261121)$/);
 return require("node:child_process").execFileSync("docker",["exec",lab,"python3","-B","/lab/source/scripts/ci/update-program-lab.py",...args],{stdio:"pipe"}).toString().trim();
}
async function main(){
 const credential=JSON.parse(fs.readFileSync(process.env.UPDATE_LAB_LOGIN,"utf8"));
  const browser=await chromium.launch(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH ? {executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH} : {channel:"chromium"});
  try {
   const sessionState=process.env.UPDATE_LAB_SESSION_STATE;
   const contextOptions={ignoreHTTPSErrors:true,viewport:{width:1440,height:900},locale:"en-US",serviceWorkers:"block"};
   if(sessionState){
    assert.equal(fs.statSync(sessionState).mode&0o077,0,"root-session state must be private");
    const anonymous=await browser.newContext({ignoreHTTPSErrors:true,serviceWorkers:"block"});
    try{
     assert.equal((await anonymous.request.get(origin+"/api/admin/updates")).status(),401);
     assert.equal((await anonymous.request.get(origin+"/__updates/status")).status(),404);
    }finally{await anonymous.close();}
   }
   const ctx=await browser.newContext(sessionState?{...contextOptions,storageState:sessionState}:contextOptions);
   const p=await ctx.newPage();p.setDefaultTimeout(20000);
   if(sessionState){
    assert.equal((await ctx.request.get(origin+"/api/admin/updates")).status(),200,"reused root session must remain authorized");
    await p.goto(origin+"/");
    await p.waitForURL(u=>u.pathname==="/");
   }else{
    assert.equal((await ctx.request.get(origin+"/api/admin/updates")).status(),401);
    assert.equal((await ctx.request.get(origin+"/__updates/status")).status(),404);
    await p.goto(origin+"/login");
    await rehearsalLogin({
      submit:async()=>{
        await p.locator("#login-email").fill(credential.email);await p.locator("#login-password").fill(credential.password);
        const response=await Promise.all([
          p.waitForResponse(r=>r.url()===origin+"/api/auth/login"&&r.request().method()==="POST"),
          p.getByRole("button",{name:/^(Sign in|登录)$/}).click()
        ]);
        return response[0];
      },
      wait:delay,
      record:value=>console.log("auth admission: "+JSON.stringify(value))
    });
    await p.waitForURL(u=>u.pathname==="/");
   }
  const noOrigin=await ctx.request.post(origin+"/api/admin/updates/check",{headers:{Origin:"https://foreign.example.test"}});assert.equal(noOrigin.status(),403);
  let versionReads=0, checkedSystem=false;
  p.on("request",r=>{if(new URL(r.url()).pathname==="/api/admin/updates")versionReads++;});
  const open=async()=>{const before=versionReads;
    if(p.url()!==origin+"/")await p.goto(origin+"/");await p.getByRole("button",{name:/^(Settings|设置)$/}).click();
    const admin=p.locator('[aria-labelledby="settings-administration-heading"]');
    if(!checkedSystem){
      await admin.getByRole("button",{name:/^(System|系统)$/}).click();
      const system=p.getByRole("dialog",{name:/^(System|系统)$/});await system.waitFor();
      assert.equal(await system.getByText(/Version updates|版本更新/).count(),0,"no version entry in ordinary System settings");
      await p.keyboard.press("Escape");checkedSystem=true;
    }
    await admin.getByRole("button",{name:/^(Runtime status|运行状态)$/}).click();
    const runtime=p.getByRole("region",{name:/^(Runtime status|运行状态)$/});
    const show=runtime.getByRole("button",{name:/^(Version updates|版本更新)$/});await show.waitFor();
    assert.equal(await show.getAttribute("aria-expanded"),"false");assert.equal(versionReads,before,"no updater access before the explicit runtime disclosure");
    await show.click();
    return runtime.getByRole("region",{name:/Version updates|版本更新/});};
  const measured=[];
  const statusURL=origin+"/__updates/status";
  const safeCode=value=>typeof value==="string"&&/^[a-z0-9_-]{1,64}$/.test(value)?value:undefined;
  const prepareDiagnostics=async()=>{
    const [response,projection]=await Promise.all([
      ctx.request.get(origin+"/api/admin/updates",{timeout:2000}).catch(()=>null),
      ctx.request.get(statusURL,{timeout:2000}).catch(()=>null),
    ]);
    const current=response?.ok()?await response.json().catch(()=>null):null;
    const status=projection?.status()===200?await projection.json().catch(()=>null):null;
    return {
      api_status:response?.status()??null,
      prepared:current?.prepared===true,
      blocked:safeCode(current?.blocked),
      plan:current?.plan?{mode:safeCode(current.plan.mode),roles:Array.isArray(current.plan.roles)?current.plan.roles.filter(r=>["api","web"].includes(r)):undefined}:undefined,
      job:current?.job?{action:safeCode(current.job.action),phase:safeCode(current.job.phase),reason:safeCode(current.job.reason)}:undefined,
      public_phase:safeCode(status?.phase),
      public_reason:safeCode(status?.reason),
      public_timings_ms:status?.timings_ms&&typeof status.timings_ms==="object"?Object.fromEntries(
        Object.entries(status.timings_ms).filter(([key,value])=>safeCode(key)&&Number.isFinite(value))
      ):undefined,
    };
  };
  const locationBefore=new Map();
  // The settings document must survive maintenance. Reload the independent
  // protected JSON in a second tab, retaining the primary tab and its focus.
  async function verifyMonitorReload(){
    const background=await ctx.newPage();
    try {
      for(const load of [()=>background.goto(statusURL), ()=>background.reload()]) {
        const response=await load();
        assert.equal(response.status(),200);
        assert.match(response.headers()["content-type"],/^application\/json/);
        assert.match(response.headers()["cache-control"],/no-store/);
        const record=await response.json();
        assert.match(record.job_hash,/^[0-9a-f]{64}$/);
        assert.ok(record.phase);assert.equal(record.id,undefined);
      }
      assert.equal((await ctx.request.get(origin+"/__updates/")).status(),404);
    } finally {await background.close();}
  }
  const confirm=async(panel,action)=>{
    locationBefore.set(action,await p.evaluate(()=>[location.href, performance.timeOrigin]));
    const statusRead=p.waitForResponse(r=>r.url()===statusURL&&r.status()===200,{timeout:60000});
    await panel.getByRole("button",{name:action==="apply"?/^(Confirm restart|确认重启)$/:/^(Confirm rollback|确认回滚)$/}).click();
    const first=await statusRead;
    assert.equal(first.request().resourceType(),"fetch");
    assert.deepEqual(await p.evaluate(()=>[location.href, performance.timeOrigin]),locationBefore.get(action));
  };
  const returnFromSuccess=async(start,panel,action)=>{
    await panel.getByRole("status").filter({hasText:action==="apply"?/^(Update complete|更新完成)$/:/^(Rollback complete|回滚完成)$/}).waitFor();
    assert.deepEqual(await p.evaluate(()=>[location.href, performance.timeOrigin]),locationBefore.get(action));
    assert.equal(await p.locator('meta[http-equiv="refresh" i]').count(),0);
    assert.equal(await panel.locator('a[href^="/__updates/"]').count(),0);
    measured.at(-1).click_to_rendered_success_ms=Math.round(performance.now()-start);
    await Promise.all([p.waitForEvent("load"),panel.getByRole("button",{name:/^(Reload page|刷新页面)$/}).click()]);
    await p.waitForURL(origin+"/");
  };
  let revisions,writeIds=[],continuityRecord;
  const write=async(label)=>{
    const title="program verification "+label+" "+crypto.randomUUID();
    const r=await ctx.request.post(origin+"/api/conversations",{data:{title,messages:[{role:"user",content_markdown:title},{role:"assistant",content_markdown:"preserve this synthetic reply"}]},headers:{Origin:origin}});
    assert.equal(r.status(),201);const created=await r.json(),id=created.conversation.id;writeIds.push(id);
    if(label==="before"){
      assert.equal(created.messages.length,2);
      continuityRecord={id,messages:[{id:created.messages[0].id,body:title},
        {id:created.messages[1].id,body:"preserve this synthetic reply"}]};
    }
  };
  if(scope){
    assert.ok(["web","api","api+web"].includes(scope)&&["cold","warm"].includes(thermal));
    revisions=JSON.parse(operator("cert",scope));await write("before");
  }
  for(const action of (args.length?args:["apply","rollback"])){
   const panel=await open();
   if(action==="apply"){
    await panel.getByRole("button",{name:/Check for updates|检查更新/}).click();
    const download=panel.getByRole("button",{name:/^Download and verify$|^下载并验证$/});await download.waitFor();
    let stopped=false,observing=false;const begin=performance.now();
    const timer=setInterval(async()=>{if(observing)return;observing=true;try{if((await ctx.request.get(origin+"/api/health")).status()!==200 ||
      (await ctx.request.get(origin+"/login")).status()!==200)stopped=true;}catch{stopped=true;}finally{observing=false;}},350);
    const restart=panel.getByRole("button",{name:/Restart to upgrade|重启并升级/});
    try{
      await download.click();
      const deadline=Date.now()+240000;let preparedAt=null,last;
      while(Date.now()<deadline){
        if(await restart.isVisible())break;
        last=await prepareDiagnostics();
        if(["refused","recovery_required"].includes(last.job?.phase)){
          console.log("update preparation terminal diagnostics: "+JSON.stringify(last));
          throw new Error(`update preparation ended in ${last.job.phase}${last.job.reason?` (${last.job.reason})`:""}`);
        }
        if(last.prepared){
          preparedAt??=Date.now();
          if(Date.now()-preparedAt>=10000){
            console.log("prepared state without restart control: "+JSON.stringify({...last,visible_text:(await panel.innerText()).slice(0,1200)}));
            throw new Error("API reports prepared but the restart control did not appear");
          }
        }
        await delay(1000);
      }
      if(!(await restart.isVisible())){
        last=await prepareDiagnostics();
        console.log("update preparation timeout diagnostics: "+JSON.stringify({...last,visible_text:(await panel.innerText()).slice(0,1200)}));
        throw new Error("restart control did not appear within 240000ms");
      }
    }finally{clearInterval(timer);}
    const elapsed=Math.round(performance.now()-begin), state=await (await ctx.request.get(origin+"/api/admin/updates")).json();
    assert.ok(!stopped && state.prepared && state.archive_bytes>0);assert.ok(state.download_ms>0 && state.ready_ms>=state.download_ms);
    measured.push({action:"prepare",archive_bytes:state.archive_bytes,download_ms:state.download_ms,ready_host_ms:state.ready_ms,click_to_ready_ms:elapsed,
      continuous_probes:true,phases_ms:state.job.timings_ms});
    console.log("prepare metrics: "+JSON.stringify(measured.at(-1)));
    if(scope){
      assert.equal(state.plan?.mode,"program");assert.deepEqual(state.plan.roles,scope.split("+"));
      // Program-only updates deliberately do not carry or require a data
      // recovery point. Data backup/restore is an independent maintenance
      // operation; application rollback keeps the mounted data current.
      assert.equal(state.plan.recovery_at,undefined);
      operator("cache",scope,thermal);
    }
    await restart.click();
   }
   else await panel.getByRole("button",{name:/Roll back to|回滚到/}).click();
   if(scope) {
    await panel.getByText(/Program-only update|仅换程序/).waitFor();
    if(process.env.UPDATE_LAB_METRICS && action==="apply"){
      const image=path.join(path.dirname(process.env.UPDATE_LAB_METRICS),`confirm-${scope}.png`);
      if(!fs.existsSync(image)) await panel.screenshot({path:image});
    }
    const expected={};
    for(const r of ["api","web"])expected[r]=mark(r,action==="apply"&&scope.split("+").includes(r)?revisions.next:revisions.old);
    const anon=await browser.newContext({ignoreHTTPSErrors:true,serviceWorkers:"block"});
    let stop=false,outage=0,maxGap=0,firstReady=null,lastGood=performance.now(),wasDown=false,samples=0;
    const continuity=await startContinuity(ctx.request,origin,continuityRecord,action);
    const start=performance.now();
    const probe=(async()=>{while(!stop){
      const replies=await Promise.all(["/login","/api/health","/api/admin/runtime-status"].map(path=>anon.request.get(origin+path,{timeout:1800}).catch(()=>null)));
      const now=performance.now(),ok=replies.every((x,i)=>x&&x.status()===[200,200,401][i]);
      samples++;
      if(!ok){wasDown=true;firstReady=null;}
      else {
        if(wasDown){outage+=now-lastGood;maxGap=Math.max(maxGap,now-lastGood);wasDown=false;}
        lastGood=now;
        const matched=replies[0].headers()["x-chat-reader-build"]===expected.web&&replies[1].headers()["x-chat-reader-build"]===expected.api;
        if(matched&&firstReady===null)firstReady=now;
        if(!matched)firstReady=null;
      }
      await Promise.all(replies.map(r=>r?.dispose())); if(!stop)await delay(90);
    }})();
    try {
      await confirm(panel,action);
      const monitorRefresh=verifyMonitorReload();
      let terminal=false,wrote=false;
      for(let i=0;i<600;i++){
        const response=await ctx.request.get(origin+"/__updates/status");assert.equal(response.status(),200);
        const s=await response.json();
        assert.ok(!["fencing","draining","backup","migration"].includes(s.phase),"no full maintenance during program-only update");
        // On a Web-only cutover the still-running real API accepts user writes.
        if(scope==="web"&&!wrote&&s.phase==="program-switch"){await write("during");wrote=true;}
        if(["refused","recovery_required","restored"].includes(s.phase))throw Error(`${action}: ${s.phase} (${s.reason})`);
        if(s.phase==="succeeded"&&firstReady!==null){terminal=true;
          measured.push({action,scope,thermal,click_to_target_ms:Math.round(firstReady-start),
            click_to_confirmed_ms:Math.round(performance.now()-start),observed_outage_upper_ms:Math.round(outage),
            max_observed_gap_ms:Math.round(maxGap),probe_samples:samples,phases_ms:s.timings_ms});break;}
        await delay(80);
      }
      await monitorRefresh;assert.ok(terminal);if(scope==="web")assert.ok(wrote,"concurrent API write while Web switches");
      const [business]=await Promise.all([continuity.finish(start),(async()=>{
        await write("after");
        for(const id of writeIds)assert.equal((await ctx.request.get(origin+"/api/conversations/"+id)).status(),200);
      })()]);
      measured.at(-1).business=business;
      console.log("program metrics: "+JSON.stringify(measured.at(-1)));
    } finally {stop=true;await probe;await anon.close();await continuity.stop();}
    await returnFromSuccess(start,panel,action);
    if(action==="apply")operator("applied",scope);
    continue;
   }
   const start=performance.now();await confirm(panel,action);
   const phases=new Set();let down=false, refreshed=false, outcome="",downAt=null,returnedAt=null,status={};
   for(let i=0;i<750;i++){
    const resp=await ctx.request.get(origin+"/__updates/status");assert.equal(resp.status(),200);
    status=await resp.json();const phase=status.phase;phases.add(phase);
    const code=(await ctx.request.get(origin+"/login")).status();
    if(!down && code===503){
     down=true;downAt=performance.now();await verifyMonitorReload();
     await panel.locator('[aria-current="step"]').waitFor();
     assert.deepEqual(await p.evaluate(()=>[location.href, performance.timeOrigin]),locationBefore.get(action));
     refreshed=true;
    }
    if(down && code===200 && returnedAt===null && (await ctx.request.get(origin+"/api/admin/updates")).status()===200)returnedAt=performance.now();
    if(["succeeded","restored","refused","recovery_required"].includes(phase)){outcome=phase;break;}
    await new Promise(r=>setTimeout(r,160));
   }
   console.log(`${action}: ${[...phases].join(" -> ")}; maintenance refresh=${refreshed}`);
   assert.equal(outcome,"succeeded");assert.ok(down&&refreshed);
   const state=await (await ctx.request.get(origin+"/api/admin/updates")).json();assert.equal(state.current,action==="apply"?"v1.1.0":"v1.0.0");
   assert.equal((await ctx.request.get(origin+"/")).status(),200);assert.equal((await ctx.request.get(origin+"/api/health")).status(),200);
   assert.notEqual(returnedAt,null);
   measured.push({action,click_to_healthy_ms:Math.round(returnedAt-start),click_to_confirmed_ms:Math.round(performance.now()-start),observed_outage_ms:Math.round(returnedAt-downAt),maintenance_refresh:refreshed,phases_ms:status.timings_ms});
   console.log(action+" metrics: "+JSON.stringify(measured.at(-1)));
   await returnFromSuccess(start,panel,action);
  }
  if(scope)operator("verify",scope);
  if(process.env.UPDATE_LAB_METRICS)fs.writeFileSync(process.env.UPDATE_LAB_METRICS,JSON.stringify(measured,null,2));
 } finally{await browser.close();}
}
main().catch(e=>{console.error(e.message);process.exitCode=1;});
