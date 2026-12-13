// Two synthetic loopback Readers intentionally issue identical device/user IDs.
// Replace only the program in a fresh test profile; reload explicitly, never install on the user's browser.
const assert=require("node:assert/strict"),fs=require("node:fs"),http=require("node:http"),path=require("node:path");
const {execFileSync}=require("node:child_process"),{createHash}=require("node:crypto");
const {unzipSync}=require("../reader/vendor/fflate-0.8.3.js");
const temp=process.env.TEMP;
assert.ok(temp&&(/^E:\\chat-reader-temp\\|^C:\\Users\\86182\\Desktop\\wkkk\\/i.test(temp)||
  process.env.CI==="true"&&path.resolve(temp)===path.resolve(process.env.RUNNER_TEMP||"not-approved")));
const out=fs.mkdtempSync(path.join(temp,"reader-instance-")),install=path.join(out,"install");
const ext="chrome-extension://gihbiofiiflkckcmomddkkjkoifkddfi/",workerURL=ext+"background.js";
const report={at:new Date().toISOString(),checks:[],packages:[],boundary:"Manual test reload, synthetic profile and loopback APIs only."};
const servers=[];let browser;
function check(ok,label){assert.ok(ok,label);report.checks.push(label);}
async function site(label){
  const calls=[],server=http.createServer(async(req,res)=>{
    const route=req.url.replace(/^\/api\/extension\/v1\//,""),auth=req.headers.authorization;
    const chunks=[];for await(const chunk of req)chunks.push(chunk);
    const body=chunks.length?JSON.parse(Buffer.concat(chunks)):null;
    const authorized=route==="pair/start"?!auth:route==="pair/poll"?!auth&&body.device_code==="pair-"+label:
      auth==="Bearer token-"+label;
    calls.push({route,authorized});res.setHeader("Content-Type","application/json");
    if(!authorized){res.writeHead(403);return res.end("{}");}
    const payload={"pair/start":{code:"DEMO",device_code:"pair-"+label,expires_in:120},
      "pair/poll":{device_id:"same-device",user_id:"same-user",refresh_token:"refresh-"+label,access_token:"token-"+label,expires_in:600},
      projects:[],capabilities:{capture:true,catalog_names:true},conversations:{items:[],has_more:false},
      distribution:{version:"0.10.1",stale:false,url:"https://not-the-install-target.test/"}};
    const op=route.split("?")[0];
    if(!Object.hasOwn(payload,op)||label==="B"&&op==="distribution"){res.writeHead(404);return res.end("{}");}
    res.end(JSON.stringify(payload[op]));
  });
  servers.push(server);await new Promise(ok=>server.listen(0,"127.0.0.1",ok));
  return {origin:"http://127.0.0.1:"+server.address().port,calls};
}
function pack(origin,label){
  const dir=path.join(out,label);fs.mkdirSync(dir);
  execFileSync(process.execPath,[path.join(__dirname,"package-reader.cjs"),origin,path.join(dir,"built"),"--zip"]);
  const leaf=fs.readdirSync(dir).find(f=>f.endsWith(".zip")),zip=fs.readFileSync(path.join(dir,leaf));
  const hash=createHash("sha256").update(zip).digest("hex"),files=unzipSync(zip);
  assert.equal(fs.readFileSync(path.join(dir,leaf+".sha256"),"utf8"),hash+"  "+leaf+"\n");
  report.packages.push({site:label,files:Object.keys(files).length,sha256:hash});return files;
}
function replace(files){
  for(const [name,bytes] of Object.entries(files)){
    const target=path.join(install,name);fs.mkdirSync(path.dirname(target),{recursive:true});fs.writeFileSync(target,bytes);
  }
}
async function connect(worker){
  return worker.evaluate(async()=>{
    await ReaderClient.trust;await ReaderClient.pair("start");
    const {pairing}=await chrome.storage.session.get("pairing");await chrome.storage.session.set({pairing:{...pairing,after:0}});
    await ReaderClient.pair("poll");return (await ReaderClient.request("same-device","projects")).ok;
  });
}
async function settings(site,expectLink){
  const page=await browser.newPage();
  try{
    await page.goto(ext+"panel.html");await page.waitForSelector("#library",{visible:true});
    check(!site.calls.some(c=>c.route==="distribution"),"no update query on library startup "+expectLink);
    // Wait for the real endpoint, including the old-site 404, not an arbitrary sleep.
    const [response]=await Promise.all([page.waitForResponse(r=>r.url()===site.origin+"/api/extension/v1/distribution"),page.click("#settings-label")]);
    assert.equal(response.status(),expectLink?200:404);
    if(expectLink)await page.waitForSelector("#distribution-update",{visible:true});
    const state=await page.evaluate(()=>({open:document.querySelector("#settings").open,
      visible:!document.querySelector("#distribution-update").hidden,url:document.querySelector("#distribution-update").getAttribute("href"),
      errors:document.querySelector(".dialog-error")?.textContent||""}));
    check(state.open&&!state.errors&&state.visible===expectLink&&state.url===(expectLink?site.origin+"/extension/devices#install":null),
      expectLink?"newer version links only to the bound site's installer":"old Reader stays usable without an update link");
  }finally{await page.close();}
}
(async()=>{
  const A=await site("A"),B=await site("B"),first=pack(A.origin,"A"),second=pack(B.origin,"B");
  assert.deepEqual(Object.keys(first),Object.keys(second));replace(first);
  process.env.PUPPETEER_TEST_EXPERIMENTAL_CHROME_FEATURES="true";
  const {default:puppeteer}=await import("puppeteer-core");
  const executablePath=process.env.READER_BROWSER||(process.platform==="win32"?
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe":"/usr/bin/google-chrome");
  browser=await puppeteer.launch({executablePath,pipe:true,headless:true,enableExtensions:true,userDataDir:path.join(out,"profile"),
    ignoreDefaultArgs:["--disable-extensions"],args:["--enable-unsafe-extension-debugging","--no-first-run","--no-proxy-server",
      "--disable-background-networking","--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"]});
  report.browser=await browser.version();
  // The first CDP load may work without Developer mode, but Chrome correctly
  // disables that installation on reload. Match the documented manual setup.
  // This changes only our fresh synthetic profile, not any user installation.
  const manager=await browser.newPage();
  try{
    await manager.goto("chrome://extensions/");
    const profile=await manager.evaluate(()=>new Promise((resolve,reject)=>{
      chrome.developerPrivate.updateProfileConfiguration({inDeveloperMode:true},()=>{
        if(chrome.runtime.lastError)return reject(Error(chrome.runtime.lastError.message));
        chrome.developerPrivate.getProfileConfiguration(resolve);
      });
    }));
    check(profile.inDeveloperMode===true,"fresh test profile explicitly enables Developer mode for manual reload");
  }finally{await manager.close();}
  await (await browser.target().createCDPSession()).send("Extensions.loadUnpacked",{path:install});
  const workerTarget=t=>t.type()==="service_worker"&&t.url()===workerURL;
  const target=await browser.waitForTarget(workerTarget),worker=await target.worker();
  const unpaired=await browser.newPage();
  try{
    await unpaired.goto(ext+"panel.html");await unpaired.waitForSelector("#pair",{visible:true});
    const state=await unpaired.evaluate(()=>({absent:document.querySelector("#instance")===null,
      text:document.querySelector("main").textContent,host:document.querySelector("#settings-instance").textContent,
      connect:!document.querySelector("#connect").hidden,review:document.querySelector("#pair-reader").href}));
    check(state.absent&&!state.text.includes(new URL(A.origin).host)&&state.host===new URL(A.origin).host&&
      state.connect&&state.review===A.origin+"/extension/devices","unpaired ordinary view omits host text but settings and authorization retain binding");
  }finally{await unpaired.close();}
  check(await connect(worker),"first packaged client pairs and reads its own catalog");
  await settings(A,true);
  await worker.evaluate(async()=>{
    await chrome.storage.local.set({jobs:[{key:"old-job",device:"same-device",phase:"check"}],hiddenTasks:["old-task"],seenWarnings:["old-warning"],
      batchPlan:{id:"old-plan"},exportJob:{id:"old-export"},destination:{device:"same-device",project:"old-project"}});
    await chrome.storage.session.set({"ticket:old":{}});
  });
  const oldReads=A.calls.length;
  report.stage="manual-rebind";
  replace(second);
  await worker.evaluate(()=>{setTimeout(()=>chrome.runtime.reload(),50);});
  const next=await (await browser.waitForTarget(t=>t!==target&&workerTarget(t))).worker();
  report.stage="verify-rebind";
  const clean=await next.evaluate(async()=>{
    await ReaderClient.trust;
    const local=await chrome.storage.local.get(null),session=await chrome.storage.session.get(null);
    let refused=false;try{await ReaderClient.request("same-device","requests/old-job");}catch{refused=true;}
    return {origin:READER_ORIGIN,binding:local.readerInstanceOrigin,refused,
      clean:["device","jobs","batchPlan","exportJob","destination","hiddenTasks","seenWarnings"].every(k=>!(k in local))&&
        ["access","pairing","ticket:old"].every(k=>!(k in session))};
  });
  check(clean.origin===B.origin&&clean.binding===B.origin&&clean.refused&&clean.clean,"rebinding clears old grants and tasks before first business request");
  check(B.calls.length===0&&A.calls.length===oldReads,"rebinding and a rejected old request send nothing to either site");
  check(await connect(next),"same IDs require new pairing at second Reader");await settings(B,false);
  check(A.calls.length===oldReads&&[...A.calls,...B.calls].every(c=>c.authorized)&&
    B.calls.every(c=>!c.route.includes("old-job")),"no cross-site credentials, old task or background request");
})().catch(async e=>{
  report.error=e.message;report.targets=browser?.targets().map(t=>({type:t.type(),url:t.url()}));
  console.error(e);process.exitCode=1;
  if(report.stage==="manual-rebind"){
    const page=await browser.newPage();try{
      const response=await page.goto(ext+"panel.html");
      report.reloadPage={status:response?.status()};
    }catch(error){report.reloadPage={error:error.message};}
    try{
      await page.goto("chrome://extensions/");
      report.extensionState=await page.evaluate(()=>new Promise(resolve=>chrome.developerPrivate.getExtensionsInfo({includeDisabled:true,includeTerminated:true},items=>
        resolve(items.filter(x=>x.id==="gihbiofiiflkckcmomddkkjkoifkddfi").map(x=>({id:x.id,state:x.state,disableReasons:x.disableReasons}))))));
    }finally{await page.close();}
  }
}).finally(async()=>{
  try{await browser?.close();}finally{
    for(const server of servers)server.close();
    fs.writeFileSync(path.join(out,"result.json"),JSON.stringify(report,null,2));console.log(JSON.stringify(report));
  }
});
