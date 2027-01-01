// Actual center controller with isolated storage/UI; no account, browser or network.
const test=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {JSDOM}=require("jsdom"),crypto=require("node:crypto");
const device={id:"00000000-0000-4000-8000-000000000001",user:"synthetic",origin:"https://reader.example.test"};
const key="00000000-0000-4000-8000-000000000002",iid="00000000-0000-4000-8000-000000000003";
const old={version:1,id:"old-plan",device:device.id,user:device.user,origin:device.origin,source:{kind:"archive",scope:"same-source"},
  attachments:true,items:[{id:"one",title:"One",group:"unknown",project:null,key,cancelled:false}],paused:true};
const sleep=n=>new Promise(r=>setTimeout(r,n));
const deferred=()=>{let resolve;const promise=new Promise(r=>{resolve=r;});return {promise,resolve};};
async function until(fn){for(let i=0;i<100;i++){if(fn())return;await sleep(5);}assert(fn(),"UI did not reach the expected state");}
async function fixture({plan=old,jobs=[],shared,search="",tabs=[],rows=[{id:"one",title:"One",group:"unknown"}],
  projects=[],sourceLookup=false,webCreate=false,frame,web,discover,wide=true,archive={},staging}={}){
  const dir=path.join(__dirname,"../reader"),dom=new JSDOM(fs.readFileSync(path.join(dir,"center.html"),"utf8"),{
    url:"https://extension.example.test/center.html"+search,runScripts:"outside-only"
  }),w=dom.window,calls=[],requests=[],messages=[],removed=[],created=[];
  // Native dialog is implemented by Chrome 116+, but not by JSDOM.
  w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
  w.HTMLDialogElement.prototype.close=function(){this.open=false;this.dispatchEvent(new w.Event("close"));};
  if(frame)Object.defineProperty(w,"ReaderFrameContext",{value:Object.freeze(frame)});
  const mediaListeners=[],media={matches:wide,addEventListener:(_name,fn)=>mediaListeners.push(fn)};
  w.matchMedia=()=>media;
  shared||={changes:[],locks:new Map(),state:{device:structuredClone(device),batchPlan:structuredClone(plan),jobs:structuredClone(jobs)}};
  const {changes,locks,state}=shared;
  const clone=x=>x===undefined?undefined:structuredClone(x);
  const backend={projects:clone(projects),sourceLookup,webCreate,status:async()=>({conversation_id:null}),discover:discover||(async()=>clone(web))};
  const storage={
    async get(keys){return Object.fromEntries((typeof keys==="string"?[keys]:keys).map(k=>[k,clone(state[k])]))},
    async set(patch){const c={};for(const [k,v] of Object.entries(patch)){c[k]={oldValue:clone(state[k]),newValue:clone(v)};state[k]=clone(v);}
      for(const fn of changes)fn(c,"local");},
    async remove(keys){for(const key of typeof keys==="string"?[keys]:keys)delete state[key];}
  };
  w.navigator.locks={request(name,opts,fn){
    const f=fn||opts;
    if(opts?.ifAvailable&&locks.has(name))return Promise.resolve(f(null));
    const task=(locks.get(name)||Promise.resolve()).catch(()=>{}).then(()=>f({name}));
    locks.set(name,task);return task.finally(()=>{if(locks.get(name)===task)locks.delete(name);});
  }};
  const dirs=shared.dirs??=new Map();
  const root={async getDirectoryHandle(name){
      if(!dirs.has(name))dirs.set(name,{kind:"directory",async removeEntry(file){removed.push(file);},async *[Symbol.asyncIterator](){}});
      return dirs.get(name);
    },async *[Symbol.asyncIterator](){yield* dirs;},
    async removeEntry(name){dirs.delete(name);removed.push(name);}};
  w.navigator.storage={getDirectory:async()=>root};w.READER_ORIGIN=device.origin;w.crypto.randomUUID=()=>crypto.randomUUID();w.TextEncoder=TextEncoder;Object.defineProperty(w.crypto,"subtle",{value:crypto.webcrypto.subtle});
  if(staging){
    w.ReaderStaging={...staging,root:async()=>staging.wrapRoot?.(root)??root};
    w.showDirectoryPicker=staging.pick;
  }
  w.ChatExportI18n={setLocale(){}};
  w.eval(fs.readFileSync(path.join(dir,"progress.js"),"utf8"));
  w.ReaderLocalArchive={open:async()=>({digest:"same-source",rows:clone(rows),...archive,
    build:async(...args)=>{calls.push("build");return archive.build ? archive.build(...args) :
      {file:{size:10},sha256:"a".repeat(64),partial:false,losses:{}};}})};
  w.ReaderClient={trust:Promise.resolve(),rememberSources:async(d,ids)=>{assert.equal(d.id,state.device.id);state.rememberedSources=Array.from(ids);},
    confirmProject:(d,name)=>backend.confirmProject(d,name),request:async(_d,p,opts={})=>{
    calls.push(p);requests.push({device:_d,path:p,method:opts.method||"GET",body:opts.body});
    return {json:async()=>p==="capabilities"?{protocol:1,import_profile:"reader-chat-v1",capture:true,resumable_capture:true,source_lookup:backend.sourceLookup,cleared_source_rebind:backend.rebind===true,web_import_project:backend.webCreate,project_management:backend.projectManagement===true}:
      p==="projects"?clone(backend.projects):p==="project-management"?{allowed:backend.projectAllowed===true,items:clone(backend.projects)}:p==="sources/status"?backend.status(_d,JSON.parse(opts.body)):p.startsWith("requests/")?{id:null}:{}};
  }};
  w.chrome={storage:{local:storage,onChanged:{addListener:f=>changes.push(f)}},tabs:{create:async args=>{created.push(clone(args));}},
    runtime:{getURL:name=>"chrome-extension://"+"a".repeat(32)+"/"+name,sendMessage:async m=>{
      calls.push(m.kind);messages.push(clone(m));
      if(m.kind==="frame-view")return {ok:true};
      if(m.kind==="wake")return {ok:true};
      if(m.kind==="panel-host")return {ok:true};
      if(m.kind==="batch-tabs")return {tabs:clone(tabs)};
      if(m.kind==="batch-discover")return backend.discover(m);
      return {};
    }}};
  // Evaluate the selection model and controller in the same window: their Set
  // constructors must match. JSDOM also supplies that realm's URLSearchParams.
  w.ReaderStore=w.chrome.storage;
  for(const file of ["routes.js","batch-model.js","center-selection.js","center-projects.js","project-manager.js","center.js"])w.eval(fs.readFileSync(path.join(dir,file),"utf8"));
  await until(()=>!w.document.querySelector("#resume-box").hidden||!plan);
  return {w,state,calls,requests,messages,removed,created,storage,shared,backend,close:()=>w.close(),
    resize(wide){media.matches=wide;for(const fn of mediaListeners)fn(media);},async choose(selected=[0]){
    const input=w.document.querySelector("#source-file");Object.defineProperty(input,"files",{value:[{name:"synthetic.zip"}],configurable:true});
    await input.onchange();await until(()=>!w.document.querySelector("#selection-step").hidden);
    const inputs=[...w.document.querySelectorAll("#source-rows input")];
    for(const index of selected){assert.ok(inputs[index],"the requested synthetic source exists");inputs[index].click();}
    await until(()=>!w.document.querySelector("#target-mode").disabled&&w.document.querySelector("#target-mappings select"));
    for(const row of w.document.querySelectorAll(".mapping-row")){const select=row.querySelector("select");
      if(["unknown","unclassified"].includes(row.dataset.group)&&select.value==="unset"){selectValue(w,select.id,"");}}

  }};
}
test("staging settings require a deliberate choice, keep cancellation harmless and recheck the owner",async()=>{
  let selected=null,changes=0;
  const f=await fixture({plan:null,search:"#storage",staging:{
    chosen:async id=>{assert.equal(id,device.id);return selected;},
    choose:async(id,folder)=>{assert.equal(id,device.id);changes++;selected=folder;},
    pick:async()=>{throw new DOMException("cancelled","AbortError");}
  }});
  try{
    const {w}=f,$=id=>w.document.getElementById("staging-"+id);
    await until(()=>$("dialog").open&&!$("pick").disabled);
    assert.equal(w.location.hash,"");assert.equal(changes,0);
    assert.match($("note").textContent,/encrypted/);assert.match($("note").textContent,/private windows/);
    await $("pick").onclick();assert.equal(changes,0);assert.equal($("error").textContent,"");
    w.showDirectoryPicker=async opts=>{assert.equal(opts.mode,"readwrite");return {name:"<synthetic>"};};
    await $("pick").onclick();assert.equal(changes,1);assert.ok(!$("reset").hidden);
    assert.match($("current").textContent,/<synthetic>/);assert.equal($("current").childElementCount,0);
    await $("reset").onclick();assert.equal(changes,2);assert.equal(selected,null);
    w.showDirectoryPicker=async()=>{f.state.device={...device,id:"different"};return {name:"another"};};
    await $("pick").onclick();assert.equal(changes,2);assert.equal(selected,null);
    assert.match($("error").textContent,/account changed/);
  }finally{f.close();}
});
// Exercise the real settings, queue, journal and receipt checks. The staging
// double models one revoked partial write and leaves ordinary OPFS to fixture().
async function interruptedFolder(t,writeError){
  const folder={name:"synthetic"},opens=[],reads=[],denied=[],leftovers=new Set();
  const unavailable=()=>Object.assign(Error("staging-folder"),{code:"STAGING_FOLDER_UNAVAILABLE"});
  let selected=null,partial,detached;
  const f=await fixture({plan:null,staging:{
    chosen:async()=>selected,pick:async()=>folder,
    async choose(_,next){
      selected=next;
      // Simulate a late orphan sweep once the old folder is accessible again.
      if(next&&detached){leftovers.delete(detached);detached=null;}
    },
    wrapRoot:opfs=>({...opfs,
      async getDirectoryHandle(name,options){
        if(name.startsWith("reader-catalogue-"))return opfs.getDirectoryHandle(name,options);
        opens.push({key:name,device:options.device,create:options.create,fresh:options.fresh});
        if(name===partial){
          if(!options.create||options.fresh!==true)throw unavailable();
          detached=partial;partial=null;
        }
        if(selected)return {external:true,key:name,async checkAccess(){if(name===partial)throw unavailable();}};
        return opfs.getDirectoryHandle(name,options);
      },
      async removeEntry(name,options){
        if(name===partial){denied.push(name);throw unavailable();}
        return opfs.removeEntry(name,options);
      }
    })
  },archive:{async build(id,dir){
    reads.push({id,dir});
    if(dir.external){partial=dir.key;leftovers.add(partial);throw writeError??unavailable();}
    return {file:{size:12},sha256:"b".repeat(64),partial:false,losses:{}};
  }}});
  t.after(()=>f.close());
  const doc=f.w.document,click=id=>doc.getElementById(id).onclick();
  const checks=()=>f.messages.filter(m=>m.kind==="panel-host").map(m=>[m.key,m.op,m.device]);
  await f.choose();await click("staging-location");await click("staging-pick");await click("staging-close");
  await click("confirm-import");
  const [{key}]=f.state.batchPlan.items,[job]=f.state.jobs;
  assert.equal(job.key,key);assert.equal(job.phase,"capture-interrupted");
  assert.equal(job.diagnostic.code,"STAGING_FOLDER_UNAVAILABLE");assert.equal(job.diagnostic.category,"local-storage");
  assert.ok(!job.active&&!job.packageReady&&!job.iid);
  assert.deepEqual(denied,[key]);assert.deepEqual(checks(),[]);
  await click("tasks-toggle");
  const location=doc.querySelector(`#task-rows [data-key="${key}"] [data-action="staging"]`);
  assert.ok(location);await location.onclick();await click("staging-reset");await click("staging-close");
  assert.equal(selected,null);assert.equal(partial,key);
  assert.equal(doc.getElementById("retry-failed").hidden,false);
  assert.equal(doc.getElementById("retry-failed").disabled,false);
  assert.equal(opens.length,1);assert.equal(reads.length,1);
  return {f,key,click,checks,opens,reads,leftovers};
}
async function retryInOPFS(t,writeError){
  const {f,key,click,checks,opens,reads,leftovers}=await interruptedFolder(t,writeError);
  const before=f.requests.length;
  await click("retry-failed");
  assert.deepEqual(opens.slice(1),[{key,device:device.id,create:true,fresh:true}]);
  assert.ok(f.requests.slice(before).some(r=>r.path==="requests/"+key&&r.device===device.id));
  const opfs=f.shared.dirs.get(key);
  assert.deepEqual(reads.map(r=>r.id),["one","one"]);assert.ok(opfs);assert.equal(reads[1].dir,opfs);
  assert.deepEqual(f.state.jobs.map(j=>j.key),[key]);assert.equal(f.state.batchPlan.items[0].key,key);
  const [sealed]=structuredClone(f.state.jobs);
  assert.equal(sealed.packageReady,true);assert.equal(sealed.phase,"upload-paused");
  assert.equal(sealed.binding.sha256,"b".repeat(64));assert.equal(sealed.binding.size,12);
  assert.deepEqual(checks(),[[key,"check",device.id]]);assert.deepEqual([...leftovers],[key]);
  await click("tasks-close");await click("staging-location");await click("staging-pick");await click("staging-close");
  assert.equal(leftovers.size,0);assert.equal(f.shared.dirs.get(key),opfs);
  assert.deepEqual(f.state.jobs,[sealed]);assert.deepEqual(checks(),[[key,"check",device.id]]);
  assert.equal(opens.length,2);assert.equal(reads.length,2);
}
test("folder permission loss: retry the same unsealed key in OPFS and preserve it across late cleanup",t=>retryInOPFS(t));
test("folder permission loss: recheck a raw NotAllowedError and recover the same key in OPFS",t=>
  retryInOPFS(t,new DOMException("interrupted write","NotAllowedError")));
test("folder permission loss: source denial with a writable output folder remains a source error",async t=>{
  let checked=false;
  const f=await fixture({plan:null,staging:{},archive:{async build(_,dir){
    dir.checkAccess=async()=>{checked=true;};
    throw new DOMException("source denied","NotAllowedError");
  }}});
  t.after(()=>f.close());
  await f.choose();await f.w.document.getElementById("confirm-import").onclick();
  const [job]=f.state.jobs;
  assert.ok(checked);assert.equal(job.diagnostic.code,"SOURCE_READ_FAILED");
  assert.ok(!job.packageReady&&!job.active);assert.ok(!f.calls.includes("panel-host"));
});
test("folder permission loss: a sealed package resumes by check without a fresh directory or source read",async t=>{
  const {f,key,click,checks,opens,reads}=await interruptedFolder(t);
  const sealed={...f.state.jobs[0],phase:"upload-paused",packageReady:true,binding:{size:23,sha256:"c".repeat(64)}};
  await f.storage.set({jobs:[sealed]});
  await click("retry-failed");
  assert.deepEqual(checks(),[[key,"check",device.id]]);
  assert.deepEqual(f.state.jobs,[sealed]);assert.equal(opens.length,1);assert.equal(reads.length,1);
});
// Let preflight return an empty receipt. Change state while the controller
// awaits the final receipt under the task lock, with the source still attached.
async function retryAtLockedReceipt({f,key,click,opens,reads},reply){
  const request=f.w.ReaderClient.request;
  let checked=false;
  f.w.ReaderClient.request=async(d,path,options)=>{
    const response=await request(d,path,options);
    if(path!=="requests/"+key||!f.shared.locks.has("reader-local-"+key))return response;
    return {json:async()=>{checked=true;return reply();}};
  };
  await click("retry-failed");
  assert.equal(checked,true);assert.equal(opens.length,1);assert.equal(reads.length,1);
  assert.deepEqual(f.state.jobs.map(j=>j.key),[key]);
}
test("folder permission loss: a device change during the receipt check prevents a fresh rebuild",async t=>{
  const scenario=await interruptedFolder(t),{f,checks}=scenario;
  await retryAtLockedReceipt(scenario,async()=>{
    await f.storage.set({device:{...device,id:crypto.randomUUID()}});
    return {id:null};
  });
  assert.notEqual(f.state.device.id,device.id);assert.equal(f.state.jobs[0].device,device.id);
  assert.ok(!f.state.jobs[0].packageReady);assert.deepEqual(checks(),[]);
});
test("folder permission loss: a newly accepted receipt prevents a fresh rebuild",async t=>{
  const scenario=await interruptedFolder(t),{f,checks}=scenario;
  await retryAtLockedReceipt(scenario,()=>({id:iid}));
  const [job]=f.state.jobs;
  assert.equal(job.iid,iid);assert.equal(job.phase,"received");assert.ok(!job.packageReady);
  assert.deepEqual(checks(),[]);
});
for(const [state,patch] of [
  ["sealed package",{phase:"upload-paused",active:false,packageReady:true,binding:{size:31,sha256:"d".repeat(64)}}],
  ["recorded receipt",{phase:"check",active:false,iid,nextCheckAt:Date.now()+60000}]
]){
  test(`folder permission loss: a ${state} in the journal prevents rebuilding after a stale empty response`,async t=>{
    const scenario=await interruptedFolder(t),{f,key,checks}=scenario;
    let latest;
    await retryAtLockedReceipt(scenario,async()=>{
      latest={...f.state.jobs[0],...patch};
      await f.storage.set({jobs:[latest]});
      return {id:null};
    });
    assert.deepEqual(f.state.jobs,[latest]);
    assert.deepEqual(checks(),patch.packageReady?[[key,"check",device.id]]:[]);
  });
}
test("catalogue cleanup only reclaims abandoned known files and respects other open centers",async()=>{
  const first=await fixture({plan:null});let second;
  try{
    await first.choose();
    const {dirs,locks}=first.shared;
    const active=[...dirs.keys()][0],orphan="reader-catalogue-"+crypto.randomUUID();
    assert.ok(active.startsWith("reader-catalogue-")&&locks.has(active));
    function entry(file){return {kind:"directory",async *[Symbol.asyncIterator](){yield [file,{kind:"file"}];}};}
    const unknown="reader-catalogue-"+crypto.randomUUID();
    dirs.set(orphan,entry("catalogue.json"));dirs.set(unknown,entry("unrelated"));
    dirs.set(key,entry("import.zip"));dirs.set("reader-catalogue-other",entry("project-names.json"));
    second=await fixture({plan:null,shared:first.shared});
    await until(()=>!dirs.has(orphan));
    assert.deepEqual(second.removed,[orphan]);
    assert.ok(dirs.has(active)&&locks.has(active));
    first.w.dispatchEvent(new first.w.Event("pagehide"));
    await until(()=>!locks.has(active));
    assert.ok(!dirs.has(active));
    assert.deepEqual([...dirs.keys()],[unknown,key,"reader-catalogue-other"]);
  }finally{first.close();second?.close();}
});
test("first import activation shows source loading, never the old source-selection step before discovery",async()=>{
  const gate=deferred(),f=await fixture({plan:null,frame:{view:"import",tab:7},tabs:[{id:7,active:true,sameWindow:true}],discover:()=>gate.promise});
  try{
    const d=f.w.document;await until(()=>f.calls.includes("batch-discover"));
    assert.equal(d.querySelector("#source-step").hidden,true);
    assert.equal(d.querySelector("#source-loading")?.hidden,false);
    gate.resolve({scope:"test-scope",groups:{},rows:[{id:"first",title:"Current source",group:"unknown"}]});
    await until(()=>!d.querySelector("#selection-step").hidden);
    assert.equal(d.querySelector("#source-step").hidden,true);
    assert.equal(d.querySelector("#source-loading").hidden,true);
    assert.equal(f.calls.filter(c=>c==="batch-discover").length,1);
  }finally{gate.resolve({error:"source-unavailable"});f.close();}
});
test("failed initial discovery leaves a usable source chooser rather than a permanent loading surface",async()=>{
  const gate=deferred(),f=await fixture({plan:null,frame:{view:"import",tab:7},tabs:[{id:7,active:true,sameWindow:true}],discover:()=>gate.promise});
  try{
    const d=f.w.document;await until(()=>f.calls.includes("batch-discover"));
    gate.resolve({error:"source-unavailable"});
    await until(()=>!d.querySelector("#source-step").hidden);
    assert.equal(d.querySelector("#source-loading").hidden,true);
    assert.equal(d.querySelector("#error").textContent,"The selected ChatGPT page could not be read. Keep its signed-in tab open and retry.");
    assert.equal(d.querySelector("#source-file").disabled,false);
    assert.equal(f.messages.some(m=>m.kind==="panel-host"),false);
  }finally{gate.resolve({error:"source-unavailable"});f.close();}
});
test("task history preserves an unchanged review row while a sibling publishes progress",async()=>{
  const target="00000000-0000-4000-8000-000000000021",sibling="00000000-0000-4000-8000-000000000022";
  const plan={...old,items:[...old.items,{id:"two",title:"Two",group:"unknown",project:null,key:sibling}]};
  const jobs=[{key,device:device.id,iid,batch:old.id,mode:"save",phase:"review",active:false,
    review:{receipt:"a".repeat(64),action:"conflict",reason:"other_source_record",partial:false,live_share:false,
      targets:[{id:target,title:"Synthetic saved copy",proof:"b".repeat(64)}]}},
    {key:sibling,device:device.id,phase:"uploading",active:true,stats:{bytesSent:10}}];
  const f=await fixture({plan,jobs});try{
    const d=f.w.document;await d.querySelector("#resume-plan").onclick();
    const row=d.querySelector(`#task-rows [data-key="${key}"]`),select=row.querySelector("select");
    select.value=target;select.dispatchEvent(new f.w.Event("change"));select.focus();
    const changed=structuredClone(f.state.jobs);changed[1].stats.bytesSent=20;
    await f.storage.set({jobs:changed});await sleep(30);
    assert.equal(d.querySelector(`#task-rows [data-key="${key}"]`),row);
    assert.equal(d.activeElement,select);assert.equal(select.value,target);
    changed[0].review.receipt="c".repeat(64);await f.storage.set({jobs:changed});
    await until(()=>d.querySelector(`#task-rows [data-key="${key}"] select`)!==select);
    assert.equal(d.querySelector(`#task-rows [data-key="${key}"] select`).value,"");
  }finally{f.close();}
});

test("ambiguous row update is disabled until an explicit target is selected",async()=>{
  const target="00000000-0000-4000-8000-000000000021";
  const jobs=[{key,device:device.id,iid,batch:old.id,mode:"save",phase:"review",active:false,
    review:{receipt:"a".repeat(64),action:"conflict",partial:false,live_share:false,
      targets:[{id:target,title:"Synthetic saved copy",proof:"b".repeat(64)}]}}];
  const f=await fixture({jobs});try{
    const d=f.w.document;await d.querySelector("#resume-plan").onclick();
    const row=d.querySelector("#task-rows li"),button=row.querySelector('[data-action="target"]'),select=row.querySelector("select");
    assert.equal(button.disabled,true);assert.equal(select.value,"");
    select.value=target;select.dispatchEvent(new f.w.Event("change"));assert.equal(button.disabled,false);
  }finally{f.close();}
});
test("conversation and project searches defer filtering until IME composition ends",async()=>{
  const f=await fixture({plan:null,rows:[{id:"one",title:"研究记录",group:"project:research"},{id:"two",title:"Other",group:"project:other"}],
    archive:{groups:{"project:research":"研究项目","project:other":"Other project"}}});
  try{
    await f.choose();const d=f.w.document,query=d.querySelector("#chat-query"),first=d.querySelector("#source-rows li");
    query.dispatchEvent(new f.w.CompositionEvent("compositionstart"));query.value="yanjiu";
    query.dispatchEvent(new f.w.InputEvent("input",{isComposing:true}));
    assert.equal(d.querySelector("#source-rows li"),first);
    query.value="研究";query.dispatchEvent(new f.w.CompositionEvent("compositionend"));
    assert.equal(d.querySelectorAll("#source-rows li").length,1);assert.equal(d.querySelector("#source-rows li").dataset.id,"one");
    const projectQuery=d.querySelector("#project-query"),group=d.querySelector('[data-group="project:research"]');
    projectQuery.dispatchEvent(new f.w.CompositionEvent("compositionstart"));projectQuery.value="yanjiu";
    projectQuery.dispatchEvent(new f.w.InputEvent("input",{isComposing:true}));assert(group.isConnected);
    projectQuery.value="研究";projectQuery.dispatchEvent(new f.w.CompositionEvent("compositionend"));
    assert(d.querySelector('[data-group="project:research"]'));assert(!d.querySelector('[data-group="project:other"]'));
  }finally{f.close();}
});
test("conflicting file policies retain the old plan without submitting the conflicting item",async()=>{
  const original={...old,attachments:false},f=await fixture({plan:original});try{
    await f.choose();await f.w.document.querySelector("#confirm-import").onclick();
    await sleep(80);
    assert.deepEqual(f.state.batchBacklog,[original]);assert.equal(f.state.batchPlan.items[0].conflictKey,key);await f.w.document.querySelector("#tasks-toggle").onclick();
    assert.match(f.w.document.querySelector("#task-rows").textContent,/Use original task.*Use current settings/);
    assert.equal(f.calls.includes("build"),false);
  }finally{f.close();}
});

test("reselect a retained preview from before the upgrade: original bytes, request key, and row decisions without opening Tasks",async()=>{
  const sourceKey=crypto.createHash("sha256").update("Reader source v1\0one").digest("hex"),proof="d".repeat(64);
  const review={action:"conflict",reason:"cleared_target",cleared_generation:proof,receipt:"b".repeat(64),source_key:sourceKey,partial:true,live_share:false,project_id:null,conversation_id:null};
  const j={key,device:device.id,batch:old.id,sourceKey,mode:"save",iid,phase:"review",active:false,review,partial:true,losses:{files:2,interactions:0,links:0},stats:{filesFailed:2}};
  const f=await fixture({sourceLookup:true,jobs:[j]});
  try{
    f.backend.rebind=true;f.backend.status=async(_d,p)=>{assert.equal(p.binding_details,true);return {conversation_id:null,rebind:proof,cleared_generation:proof};};
    await f.choose();const doc=f.w.document,button=doc.querySelector("#confirm-import");await button.onclick();
    const row=doc.querySelector("#source-rows li"),action=()=>row.querySelector('button[data-action="review"]');await until(action);
    assert(doc.querySelector("#tasks-step").hidden);assert.equal(f.state.jobs.length,1);assert.equal(f.state.jobs[0].approval.key,key);
    assert.equal(f.state.jobs[0].approval.rebind,proof);assert(!f.calls.includes("build"));assert.match(row.textContent,/2 missing files/);
    const selected=row.querySelector("input");action().focus();await action().onclick();
    const command=f.messages.find(m=>m.decision);assert.equal(command.key,key);assert.equal(command.decision.rebind,proof);
    assert.equal(command.decision.accept_partial,true);assert(!command.decision.separate);assert(selected.checked);
  }finally{f.close();}
});

test("a prior failed or remotely cancelled item allows a new unrelated batch without discarding its receipt",async()=>{
  for(const phase of ["attention","cancelled"]){
    const job={key,device:device.id,iid,active:false,phase,batch:old.id,mode:"save",
      diagnostic:phase==="attention"?{category:"server",stage:"commit",code:"TASK_FAILED",recovery:"system_support"}:null};
    const f=await fixture({jobs:[job],rows:[{id:"other",title:"Another chat",group:"unknown"}]});
    try{
      await f.choose();await f.w.document.querySelector("#confirm-import").onclick();
      assert.equal(f.state.batchPlan.items[0].id,"other");
      assert.deepEqual(f.state.jobs.find(j=>j.key===key),job);
      assert.ok(f.calls.includes("build"));
    }finally{f.close();}
  }
});
test("a transient pre-upload receipt failure does not hold its sibling and reselection keeps the original request key",async()=>{
  const f=await fixture({plan:null,sourceLookup:true,rows:["a","b"].map(id=>({id,title:id,group:"unknown"}))});
  try{
    f.backend.rebind=true;const request=f.w.ReaderClient.request;
    let offlineKey,offline=true;
    f.w.ReaderClient.request=async(d,p,opts)=>{
      if(p.startsWith("requests/")&&(!offlineKey||p===offlineKey)&&offline){offlineKey=p;throw Object.assign(Error("fixture"),{status:503});}
      return request(d,p,opts);
    };
    await f.choose([0,1]);const doc=f.w.document;await doc.querySelector("#confirm-import").onclick();
    const first=f.state.batchPlan.items[0],j=f.state.jobs.find(j=>j.key===first.key);
    assert.equal(j.phase,"waiting-reader");assert.equal(f.calls.filter(v=>v==="build").length,1);assert.equal(offlineKey,"requests/"+first.key);
    offline=false;await f.choose([0]);await doc.querySelector("#confirm-import").onclick();
    assert.equal(f.state.batchPlan.items[0].key,first.key);assert.equal(f.state.batchPlan.items[0].keptKey,undefined);
    assert.equal(f.state.jobs.filter(j=>j.key===first.key).length,1);assert.equal(f.calls.filter(v=>v==="build").length,2);
    assert.equal(f.state.jobs.find(j=>j.key===first.key).batch,f.state.batchPlan.id);
  }finally{f.close();}
});

test("a mixed selection keeps A's outstanding original and still stages B; viewing A from the result does not send it",async()=>{
  const originalJob={device:device.id,key,iid,active:true,batch:old.id,phase:"processing"};
  const f=await fixture({jobs:[originalJob],rows:[{id:"one",title:"One",group:"unknown"},{id:"two",title:"Two",group:"unknown"}]});
  try{
    await f.choose([0,1]);const d=f.w.document;await d.querySelector("#confirm-import").onclick();
    const items=f.state.batchPlan.items,a=items.find(i=>i.id==="one"),b=items.find(i=>i.id==="two");
    assert.equal(a.keptInPlan,old.id);assert.equal(a.keptKey,key);assert.equal(a.skipped,undefined);
    assert.equal(b.skipped,undefined);assert.deepEqual(f.state.batchBacklog,[old]);assert.deepEqual(f.state.rememberedSources,["one","two"]);
    assert.equal(f.calls.filter(c=>c==="build").length,1);assert.deepEqual(f.state.jobs.find(j=>j.key===key),originalJob);assert.equal(f.state.jobs.length,2);assert.ok(f.state.jobs.find(j=>j.key===b.key));
    await d.querySelector("#tasks-toggle").onclick();
    const original=d.querySelector('[data-action="original"]');assert.equal(original.disabled,false);
    const writes=f.messages.filter(m=>m.kind==="panel-host").length;
    await original.onclick();assert.match(d.querySelector("#task-rows").textContent,/One/);assert.doesNotMatch(d.querySelector("#task-rows").textContent,/Two/);
    assert.equal(f.messages.filter(m=>m.kind==="panel-host").length,writes);assert.deepEqual(f.state.batchBacklog,[old]);
  }finally{f.close();}
});
test("a new disjoint batch preserves an unsent plan's item key, target and file choice and it remains selectable after reopening",async()=>{
  const p={...structuredClone(old),attachments:false};
  p.items[0].project="00000000-0000-4000-8000-000000000051";
  const f=await fixture({plan:p,rows:[{id:"B",title:"B",group:"unknown"}]});let reopened;
  try{
    await f.choose();await f.w.document.querySelector("#confirm-import").onclick();
    assert.equal(f.state.batchPlan.items[0].id,"B");assert.deepEqual(f.state.batchBacklog,[p]);
    assert.equal(f.calls.filter(v=>v==="build").length,1);
    reopened=await fixture({shared:f.shared});const d=reopened.w.document;
    assert.equal(d.querySelector("#retained-plans").hidden,false);
    d.querySelector("#retained-plans").value=p.id;d.querySelector("#retained-plans").onchange();
    await d.querySelector("#resume-plan").onclick();assert.match(d.querySelector("#task-rows").textContent,/One/);
    assert.deepEqual(f.state.batchBacklog[0],p);assert.equal(reopened.messages.filter(m=>m.kind==="panel-host").length,0);
  }finally{reopened?.close();f.close();}
});
test("an unavailable Reader allows a local queue using only the same device's cached targets, with no upload",async()=>{
  const f=await fixture({plan:null});try{
    f.state.importTargets={device:device.id,user:device.user,origin:device.origin,projects:[]};
    const online=f.w.ReaderClient.request;
    f.w.ReaderClient.request=async()=>{throw new f.w.TypeError("private network details");};
    await f.choose();const d=f.w.document;assert.match(d.querySelector("#confirm-import").textContent,/Queue 1/);
    await d.querySelector("#confirm-import").onclick();
    assert.equal(f.state.batchPlan.items[0].id,"one");assert.equal(f.calls.includes("build"),false);
    assert.equal(f.messages.filter(m=>m.kind==="panel-host").length,0);assert.doesNotMatch(d.body.textContent,/private network details/);
    f.w.ReaderClient.request=online;
    f.w.dispatchEvent(new f.w.Event("online"));await until(()=>f.messages.some(m=>m.kind==="panel-host"));
    assert.equal(f.calls.filter(v=>v==="build").length,1);
  }finally{await sleep(10);f.close();}
});
test("a verified archive can be rebuilt once after a confirmed full-import failure; its sibling is not replayed",async()=>{
  const digest="8".repeat(64),reached=[],commits=[],f=await fixture({plan:null,sourceLookup:true,
    rows:["A","B"].map(id=>({id,title:id,group:"unknown"})),archive:{digest,build:async id=>{
      reached.push(id);return {file:{size:3},sha256:"a".repeat(64),partial:false,losses:{}};
    }}});
  try{
    f.w.ReaderClient.json=(method,p)=>({method,body:JSON.stringify(p)});
    const send=f.w.chrome.runtime.sendMessage;
    f.w.chrome.runtime.sendMessage=async m=>{
      const reply=await send(m);
      if(m.kind==="panel-host"&&m.op==="check"){
        const list=structuredClone(f.state.jobs),j=list.find(j=>j.key===m.key),first=j.title==="A"&&!j.replacementOf;
        assert.deepEqual(j.intent,{version:1,user:device.user,scope:digest,branch:digest,project:null,textOnly:false,existing:null});
        Object.assign(j,{active:false,packageReady:false,binding:null,iid:crypto.randomUUID(),
          ...(first?{phase:"attention",recoveryAction:"recapture",diagnostic:{category:"server",stage:"commit",code:"TASK_FAILED",recovery:"system_support"}}:
            {phase:"done",cid:crypto.randomUUID(),result:{completeness:"complete",action:"created"}})});
        if(!first)commits.push(j.title);
        await f.storage.set({jobs:list});
      }
      return reply;
    };
    await f.choose([0,1]);assert(!f.requests.some(r=>r.path==="sources/status"));
    await f.w.document.querySelector("#confirm-import").onclick();
    assert.deepEqual(reached,["A","B","A"],JSON.stringify({error:f.w.document.querySelector("#error").textContent,phases:f.state.jobs.map(j=>[j.title,j.phase,!!j.intent,j.recoveryAction,f.w.ReaderProgress.canRecapture(j)]),calls:f.calls}));assert.deepEqual(commits,["B","A"]);
    const [a,b,newA]=f.state.jobs;assert.equal(a.replacedBy,newA.key);assert.equal(a.recaptureUsed,true);
    assert.equal(newA.replacementOf,a.key);assert.equal(f.state.batchPlan.items[0].key,newA.key);assert.equal(f.state.batchPlan.items[1].key,b.key);
    assert.equal(f.w.document.querySelector("#error").textContent,"");
  }finally{f.close();}
});
test("resume wakes the host even when every item already has an active server receipt",async()=>{
  const f=await fixture({jobs:[{device:device.id,key,iid,active:true,phase:"received",local:true,batch:old.id}]});
  try{
    f.w.document.querySelector("#resume-plan").click();await until(()=>!f.w.document.querySelector("#tasks-step").hidden);
    await sleep(20);f.calls.length=0;
    f.w.document.querySelector("#continue-queue").click();await sleep(80);
    assert.ok(f.calls.includes("wake"),"queue continuation must not depend on a previous view opening the host");
    assert.equal(f.calls.includes("build"),false);
  }finally{f.close();}
});
test("resume waits for an active capture without a receipt instead of staging it again",async()=>{
  const job={device:device.id,key,active:true,phase:"reading",local:true,batch:old.id};
  const f=await fixture({jobs:[job]});let timeout;
  try{
    await f.w.document.querySelector("#resume-plan").onclick();
    // Make the original source available, so a regressed controller would really
    // rebuild it rather than merely fail with "source needed".
    const input=f.w.document.querySelector("#resume-file");
    Object.defineProperty(input,"files",{value:[{name:"synthetic.zip"}],configurable:true});
    await input.onchange();
    assert.equal(f.w.document.querySelector("#resume-file-label").hidden,true);
    assert.equal(f.state.jobs[0].iid,undefined);
    f.calls.length=0;
    let settled=false;
    const run=f.w.document.querySelector("#continue-queue").onclick().then(()=>{settled=true;});
    await until(()=>f.calls.includes("wake"));await sleep(80);
    assert.equal(settled,false,"the existing capture is still active");
    assert.equal(f.calls.some(p=>p.startsWith("requests/")),false,"do not infer absence from a not-yet-created receipt");
    assert.equal(f.calls.includes("build"),false,"do not rebuild an active capture");
    assert.equal(f.calls.includes("panel-host"),false,"do not request a second transfer while capture is active");
    assert.equal(f.state.jobs[0].phase,"reading");
    // The original host finishes the existing item; the controller must observe
    // its terminal state, not require a source reread or another submission.
    await f.storage.set({jobs:[{...job,iid,active:false,phase:"done",
      result:{completeness:"complete",action:"created"}}]});
    await Promise.race([run,new Promise((_,reject)=>{
      timeout=setTimeout(()=>reject(Error("Queue did not observe the original capture completion")),2000);
    })]);
    assert.equal(f.state.batchPlan.id,old.id);
    assert.equal(f.state.batchPlan.paused,true);
    assert.equal(f.state.jobs.length,1);
    assert.equal(f.state.jobs[0].key,key);
    assert.equal(f.state.jobs[0].iid,iid);
    assert.equal(f.calls.some(p=>p==="build"||p.startsWith("requests/")||p==="panel-host"),false);
    assert.equal(f.w.document.querySelector("#error").textContent,"");
  }finally{clearTimeout(timeout);f.close();}
});

const reviewJob=()=>({device:device.id,key,iid,active:false,phase:"review",local:true,batch:old.id,
  sourceKey:"synthetic-original",review:{receipt:"synthetic-review-1",partial:true,live_share:true,action:"conflict"}});
const skipButton=w=>[...w.document.querySelectorAll("#task-rows button")].find(b=>b.textContent==="Skip; keep original");

test("skip review only dismisses this plan item, preserves the original receipt and source, and allows a new plan",async()=>{
  const job=reviewJob(),f=await fixture({jobs:[job]});
  try{
    await f.w.document.querySelector("#resume-plan").onclick();
    const skip=skipButton(f.w);assert.ok(skip);
    f.calls.length=f.requests.length=f.messages.length=f.removed.length=0;
    await skip.onclick();
    assert.equal(f.state.batchPlan.items[0].skipped,true);
    assert.equal(f.state.batchPlan.items[0].cancelled,false);
    assert.deepEqual(f.state.jobs,[job],"skipping does not approve, cancel or replace the server job");
    assert.deepEqual(f.requests.filter(r=>r.method!=="GET"),[]);assert.deepEqual(f.messages.filter(m=>m.kind!=="batch-tabs"),[]);assert.deepEqual(f.removed,[]);
    assert.match(f.w.document.querySelector("#task-rows").textContent,/Review remains available in Reader/);
    assert.equal(skipButton(f.w),undefined);
    assert.equal(f.w.document.querySelector("#continue-queue").hidden,true);
    await f.w.document.querySelector("#new-import").onclick();
    assert.equal(f.state.batchPlan,undefined);
    assert.deepEqual(f.state.jobs,[job],"the original review survives starting another plan");
    assert.deepEqual(f.requests.filter(r=>r.method!=="GET"),[]);assert.deepEqual(f.messages.filter(m=>m.kind!=="batch-tabs"),[]);assert.deepEqual(f.removed,[]);
    assert.equal(f.w.document.querySelector("#source-step").hidden,false);
    assert.equal(f.w.document.querySelector("#error").textContent,"");
  }finally{f.close();}
});

test("stale review skip is rejected after each receipt replacement, without commit, cancel or source removal",async()=>{
  let job=reviewJob();const f=await fixture({jobs:[job]});
  try{
    await f.w.document.querySelector("#resume-plan").onclick();
    for(const receipt of ["synthetic-review-2","synthetic-review-3"]){
      const stale=skipButton(f.w);assert.ok(stale);
      job={...job,review:{...job.review,receipt}};
      await f.storage.set({jobs:[job]});
      await until(()=>skipButton(f.w)!==stale);
      f.calls.length=f.requests.length=f.messages.length=f.removed.length=0;
      await stale.onclick();
      assert.match(f.w.document.querySelector("#error").textContent,/State changed/);
      assert.equal(f.state.batchPlan.items[0].skipped,undefined);
      assert.deepEqual(f.state.jobs,[job],"old UI must not act on a replacement receipt");
      assert.deepEqual(f.requests.filter(r=>r.method!=="GET"),[]);assert.deepEqual(f.messages.filter(m=>m.kind!=="batch-tabs"),[]);assert.deepEqual(f.removed,[]);
    }
    await skipButton(f.w).onclick();
    assert.equal(f.state.batchPlan.items[0].skipped,true,"the freshly reviewed receipt can still be skipped");
    assert.deepEqual(f.state.jobs,[job]);
    assert.deepEqual(f.requests.filter(r=>r.method!=="GET"),[]);assert.deepEqual(f.messages.filter(m=>m.kind!=="batch-tabs"),[]);assert.deepEqual(f.removed,[]);
  }finally{f.close();}
});

test("another center window can cancel the next item while the first is building; the running queue never submits that cancelled item",async()=>{
  const secondKey="00000000-0000-4000-8000-000000000005";
  const plan={...structuredClone(old),items:[{...old.items[0]},
    {...old.items[0],id:"two",title:"Two",key:secondKey}]};
  const f=await fixture({plan}),other=await fixture({shared:f.shared}),built=[];
  try{
    await f.w.document.querySelector("#resume-plan").onclick();
    await other.w.document.querySelector("#resume-plan").onclick();
    f.w.ReaderLocalArchive.open=async()=>({digest:"same-source",rows:plan.items.map(i=>({id:i.id,title:i.title,group:i.group})),
      async build(id){
        built.push(id);
        if(id==="one"){
          await other.w.document.querySelector("#cancel-pending").onclick();
          assert.equal(f.state.batchPlan.items[0].cancelled,false,"the active first item cannot be cancelled here");
          assert.equal(f.state.batchPlan.items[1].cancelled,true);
        }
        return {file:{size:10},sha256:"a".repeat(64),partial:false,losses:{}};
      }});
    const send=f.w.chrome.runtime.sendMessage;
    f.w.chrome.runtime.sendMessage=async m=>{
      const reply=await send(m);
      if(m.kind==="panel-host")await f.storage.set({jobs:f.state.jobs.map(j=>j.key===m.key?
        {...j,iid,active:false,packageReady:false,phase:"done",result:{completeness:"complete",action:"created"}}:j)});
      return reply;
    };
    const input=f.w.document.querySelector("#resume-file");
    Object.defineProperty(input,"files",{value:[{name:"synthetic.zip"}],configurable:true});
    await input.onchange();
    await f.w.document.querySelector("#continue-queue").onclick();
    assert.deepEqual(built,["one"]);
    assert.deepEqual(f.messages.filter(m=>m.kind==="panel-host").map(m=>m.key),[key]);
    assert.equal(f.requests.some(r=>r.path==="requests/"+secondKey),false);
    assert.equal(f.state.batchPlan.items[1].cancelled,true);
    assert.equal(f.state.jobs.some(j=>j.key===secondKey),false);
    assert.equal(f.w.document.querySelector("#error").textContent,"");
    assert.equal(other.w.document.querySelector("#error").textContent,"");
  }finally{f.close();other.close();}
});

test("a URL hint alone never chooses between accounts or starts capture",async()=>{
 const f=await fixture({search:"?tab=17",tabs:[{id:8,title:"Other synthetic tab"},{id:17,title:"Requested synthetic tab"}]});try{
 await until(()=>f.w.document.querySelectorAll("#web-tabs button").length===2);
 assert.deepEqual(f.messages.map(m=>m.kind),["batch-tabs"]);assert.equal(f.requests.length,0);
 assert.match(f.w.document.querySelector("#web-tabs button").textContent,/Requested synthetic tab/);assert(f.w.document.querySelector("#selection-step").hidden);
 }finally{f.close();}});

const sourceRows=()=>["one","two","three"].map(id=>({id,title:"Synthetic "+id,group:"unknown"}));
const projectA="00000000-0000-4000-8000-000000000011",projectB="00000000-0000-4000-8000-000000000012";
const projectRows=()=>[{id:projectA,name:"Synthetic A"},{id:projectB,name:"Synthetic B"}];
function selectValue(w,id,value){
  const select=w.document.getElementById(id);select.value=value;
  select.dispatchEvent(new w.Event("change"));assert.equal(select.value,value);
}

const mappingFixture={plan:null,webCreate:true,rows:[{id:"first",title:"Conversation One",group:"project:known"},
  {id:"second",title:"Conversation Two",group:"project:opaque"}],archive:{groups:{"project:known":"Synthetic A"}}};
const mappingRow=(f,i)=>f.w.document.querySelector("#mapping-"+i).closest(".mapping-row");
const submitName=(f,i)=>mappingRow(f,i).querySelector("form").onsubmit(new f.w.Event("submit",{cancelable:true}));
test("destination panel keeps single-source mapping simple and closes without clearing choices or drafts",async()=>{
  const f=await fixture({...mappingFixture,projects:projectRows()});try{
    await f.choose([0]);const d=f.w.document,trigger=d.querySelector("#destination-summary"),panel=d.querySelector("#destination-options");
    assert.equal(panel.hidden,true);assert.equal(trigger.getAttribute("aria-expanded"),"false");
    assert.equal(d.querySelector("#mapping-tools").hidden,true,"one source needs no mapping mode selector");
    assert.equal(mappingRow(f,0).querySelector(".mapping-count").textContent,"1 conversation");
    trigger.click();assert.equal(panel.hidden,false);assert.equal(d.activeElement.id,"mapping-0");
    selectValue(f.w,"mapping-0",projectA);selectValue(f.w,"mapping-0","create");
    const field=d.querySelector("#mapping-0-name");field.value="Unsubmitted name";field.dispatchEvent(new f.w.Event("input"));
    field.dispatchEvent(new f.w.KeyboardEvent("keydown",{key:"Escape",bubbles:true,cancelable:true}));
    assert.equal(panel.hidden,true);assert.equal(d.activeElement,trigger);
    trigger.click();assert.equal(d.querySelector("#mapping-0-name").value,"Unsubmitted name");
    d.querySelector("#chat-query").dispatchEvent(new f.w.Event("pointerdown",{bubbles:true}));
    assert.equal(panel.hidden,true);assert.equal(d.querySelector("#source-rows input").checked,true);
    trigger.click();f.w.dispatchEvent(new f.w.CustomEvent("reader-surface-state",{detail:{active:false}}));
    assert.equal(panel.hidden,true);assert.equal(trigger.getAttribute("aria-expanded"),"false");
    assert.equal(d.querySelector("#mapping-0-name").value,"Unsubmitted name");
    assert.equal(f.state.batchPlan,null);assert.equal(f.state.batchMappings,undefined);assert(!f.calls.includes("build"));
    mappingRow(f,0).querySelector(".mapping-actions button[type=button]").click();
    assert.equal(d.querySelector("#mapping-0").value,projectA);
  }finally{f.close();}
});
test("multiple source mappings retain independent choices when switching presentation mode",async()=>{
  const f=await fixture({...mappingFixture,projects:projectRows()});try{
    await f.choose([0,1]);const d=f.w.document;
    assert.equal(d.querySelector("#mapping-tools").hidden,false);
    selectValue(f.w,"mapping-0",projectA);selectValue(f.w,"mapping-1",projectB);
    selectValue(f.w,"target-mode","one");selectValue(f.w,"mapping-0","");
    assert.equal(mappingRow(f,0).querySelector(".mapping-count").textContent,"2 conversations");
    selectValue(f.w,"target-mode","groups");
    assert.equal(d.querySelector("#mapping-0").value,projectA);assert.equal(d.querySelector("#mapping-1").value,projectB);
    d.querySelector("#destination-summary").click();d.querySelector("#destination-close").click();
    assert.equal(d.activeElement.id,"destination-summary");assert.equal(d.querySelectorAll("#source-rows input:checked").length,2);
    assert.equal(f.state.batchPlan,null);assert.equal(f.state.batchMappings,undefined);
  }finally{f.close();}
});
test("compact destinations keep all choices in their picker and late source names only update labels",async()=>{
  const f=await fixture(mappingFixture);try{
    await f.choose([0,1]);const d=f.w.document;
    assert.equal(d.querySelector("#mapping-tools").parentElement.className,"destination-head");
    assert.equal(d.querySelectorAll(".mapping-target>button").length,0);
    const line=mappingRow(f,0),select=line.querySelector("select"),create=[...select.options].find(o=>o.value==="create");
    assert.equal(create.textContent,"Create same-name project…");assert.equal(select.value,"unset");
    assert.equal(line.querySelector("label").htmlFor,select.id);assert.equal(line.querySelector(".mapping-arrow").getAttribute("aria-hidden"),"true");
    line.updateSource("Updated source name","","");assert.equal(create.textContent,"Create project…");
    assert.equal(line.querySelector("label").textContent,"Updated source name");assert.equal(select.value,"unset");
    assert.equal(d.querySelectorAll("#source-rows input:checked").length,2);assert.equal(f.state.batchPlan,null);
    assert.equal(d.querySelector("#confirm-import").disabled,true);assert(!f.calls.includes("build"));
  }finally{f.close();}
});
test("an already mapped project can create from the same picker without submitting the action sentinel",async()=>{
  const f=await fixture({...mappingFixture,projects:[projectRows()[0]]});try{
    await f.choose([0]);const d=f.w.document;
    selectValue(f.w,"mapping-0",projectA);
    assert.equal(mappingRow(f,0).querySelector(".mapping-target>button"),null,"no duplicate action below the destination picker");
    selectValue(f.w,"mapping-0","create");
    assert(d.querySelector("#mapping-0-name"));assert.equal(d.querySelector("#confirm-import").disabled,true);
    assert(!f.calls.includes("build"));
    mappingRow(f,0).querySelector(".mapping-actions button[type=button]").click();
    assert.equal(d.querySelector("#mapping-0").value,projectA);
    assert.equal(d.querySelector("#confirm-import").disabled,false);
  }finally{f.close();}
});
test("unnamed groups stay distinguishable in the directory and mapping without exposing identifiers",async()=>{
  const a="g-p-"+"a".repeat(32),b="g-p-"+"b".repeat(32),groups={["project:"+a]:a+"-slug"};
  const rows=[a,b,"named"].map((id,i)=>({id:"row"+i,title:"Example "+i,group:"project:"+id}));
  groups["project:named"]="Research";
  const f=await fixture({plan:null,rows,archive:{groups},projects:[{id:projectA,name:projectA}]});
  try{
    await f.choose([0,1,2]); const d=f.w.document;
    const unknown=[...d.querySelectorAll("#target-mappings .mapping-row label")].map(n=>n.textContent);
    assert.notEqual(unknown[0],unknown[1]);assert.equal(unknown[2],"Research");
    for(const id of [a,b,projectA]){
      assert.ok(!d.querySelector("#target-mappings").textContent.includes(id));
      assert.ok(!d.querySelector("#project-groups").textContent.includes(id));
      assert.ok(![...d.querySelectorAll("#selection-step [aria-label]")].some(n=>n.getAttribute("aria-label").includes(id)));
    }
    assert.match(mappingRow(f,0).textContent,/Example 0/);
    assert.match(mappingRow(f,1).textContent,/Example 1/);
    assert.ok([...d.querySelector("#mapping-0").options].some(o=>o.value===projectA));
    selectValue(f.w,"mapping-0","create");
    assert.equal(d.querySelector("#mapping-0-name").value,"","a display fallback cannot seed a project name");
  }finally{f.close();}
});
test("a malformed archive conversation preserves final measured progress and does not block its healthy sibling",async()=>{
  const reached=[],rows=sourceRows().slice(0,2);
  const f=await fixture({plan:null,rows,archive:{async build(id,dir,{report}){
    reached.push(id);
    if(id==="one"){
      report({stage:"messages",done:1,textBytes:5});report({stage:"messages",done:2,textBytes:17});
      throw Object.assign(Error("synthetic-private-body"),{code:"SOURCE_FORMAT_INVALID"});
    }
    return {file:{size:10},sha256:"a".repeat(64),partial:false,losses:{}};
  }}});
  try{
    await f.choose([0,1]);await f.w.document.querySelector("#confirm-import").onclick();
    assert.deepEqual(reached,["one","two"]);
    const [bad,good]=f.state.batchPlan.items.map(i=>f.state.jobs.find(j=>j.key===i.key));
    assert.equal(bad.phase,"capture-interrupted");assert.ok(!bad.active&&!bad.packageReady&&!bad.iid);
    assert.equal(bad.diagnostic.code,"SOURCE_FORMAT_INVALID");assert.equal(bad.step.textBytes,17);assert.equal(bad.step.done,2);
    assert.equal(bad.diagnostic.stage,"messages");assert.ok(good.packageReady);
    assert.ok(!JSON.stringify(f.state.jobs).includes("synthetic-private-body"));
    assert.match(f.w.document.querySelector("#source-rows .row-progress").textContent,/source format/i);await f.w.document.querySelector("#tasks-toggle").onclick();
    assert.match(f.w.document.querySelector("#task-rows").textContent,/source format/i);
  }finally{f.close();}
});
test("storage, cancellation and ownership failures still stop the batch; unknown errors never expose their payload",async()=>{
  for(const error of [
    Object.assign(Error("private storage payload"),{name:"QuotaExceededError"}),
    Object.assign(Error("private cancellation payload"),{name:"AbortError"}),
    Error("owner-changed"),Error("private unknown payload")
  ]){
    const reached=[],f=await fixture({plan:null,rows:sourceRows().slice(0,2),archive:{async build(id){
      reached.push(id);throw error;
    }}});
    try{
      await f.choose([0,1]);await f.w.document.querySelector("#confirm-import").onclick();
      assert.deepEqual(reached,["one"]);assert.ok(f.state.batchPlan.paused);
      assert.equal(f.state.jobs.filter(j=>j.phase==="done").length,0);
      assert.ok(!JSON.stringify(f.state.jobs).includes("private"));
      assert.ok(!f.w.document.querySelector("#error").textContent.includes("private"));
    }finally{f.close();}
  }
});
test("same-name reuse and explicitly named creation freeze only the verified Reader UUIDs in the import plan",async()=>{
  const f=await fixture({...mappingFixture,projects:[projectRows()[0]]});try{
    await f.choose([0,1]);const doc=f.w.document;
    assert.equal(doc.querySelector("#mapping-0").value,"unset");
    assert.match([...doc.querySelector("#mapping-0").options].find(o=>o.value===projectA).textContent,/same name/i);
    selectValue(f.w,"mapping-0",projectA);
    assert.equal(doc.querySelector("#mapping-0").value,projectA);
    selectValue(f.w,"mapping-1","create");
    const field=doc.querySelector("#mapping-1-name");assert.equal(field.value,"");assert.equal(doc.activeElement,field);
    assert.match(mappingRow(f,1).textContent,/Conversation Two/);
    assert.equal(doc.querySelector("#confirm-import").disabled,false,"an unresolved sibling must not block the ready row");assert.match(doc.querySelector("#confirm-import").textContent,/Import 1/);
    field.value="  Synthetic B  ";field.dispatchEvent(new f.w.Event("input"));
    const created=[];f.backend.confirmProject=async(d,name)=>{created.push([d.id,name]);f.backend.projects.push(projectRows()[1]);return projectB;};
    await submitName(f,1);assert.deepEqual(created,[[device.id,"Synthetic B"]]);
    assert.equal(doc.querySelector("#mapping-1").value,projectB);assert.equal(doc.querySelector("#mapping-0").value,projectA);
    assert.equal(doc.querySelector("#confirm-import").disabled,false);assert.equal(f.state.batchPlan,null);
    const send=f.w.chrome.runtime.sendMessage;f.w.chrome.runtime.sendMessage=async m=>{
      const response=await send(m);
      if(m.kind==="panel-host")await f.storage.set({jobs:f.state.jobs.map(j=>j.key===m.key?{...j,iid,active:false,packageReady:false,phase:"done"}:j)});
      return response;
    };
    assert.equal(f.state.batchMappings,undefined,"viewing and editing destinations does not remember them");
    assert.equal(f.state.rememberedSources,undefined);await doc.querySelector("#confirm-import").onclick();
    assert.deepEqual(f.state.batchPlan.items.map(i=>i.project),[projectA,projectB]);
    assert.deepEqual(f.state.batchMappings[0].targets,{"project:known":projectA,"project:opaque":projectB});
    assert.deepEqual(f.state.rememberedSources,["first","second"]);
  }finally{f.close();}
});
test("unknown create result preserves the draft; a fresh exact-name choice uses the existing project without creating twice",async()=>{
  const f=await fixture(mappingFixture);try{
    await f.choose();selectValue(f.w,"mapping-0","create");assert.equal(f.w.document.querySelector("#mapping-0-name").value,"Synthetic A");
    let count=0;f.backend.confirmProject=async()=>{count++;f.backend.projects=projectRows();throw Error("lost reply");};
    await submitName(f,0);assert.match(mappingRow(f,0).textContent,/refresh/i);assert.equal(f.w.document.querySelector("#confirm-import").disabled,true);
    await f.w.document.querySelector("#reload-projects").onclick();await submitName(f,0);
    assert.equal(count,1);assert.equal(f.w.document.querySelector("#mapping-0").value,projectA);
  }finally{f.close();}
});
test("older Reader can create in its sidebar and the next refresh resolves only the originating named row",async()=>{
  const f=await fixture({...mappingFixture,webCreate:false});try{
    await f.choose([0,1]);selectValue(f.w,"mapping-0","create");await submitName(f,0);
    assert.deepEqual(f.created,[{url:device.origin+"/"}]);assert.match(mappingRow(f,0).textContent,/sidebar/i);
    assert.equal(f.w.document.querySelector("#confirm-import").disabled,true);
    f.backend.projects=projectRows();await f.w.document.querySelector("#reload-projects").onclick();
    assert.equal(f.w.document.querySelector("#mapping-0").value,projectA);assert.equal(f.w.document.querySelector("#mapping-1").value,"unset");
    assert.ok(f.requests.every(r=>r.method==="GET"));
  }finally{f.close();}
});
test("URL-slug aliases retain a remembered destination or explicit Unclassified; conflicting past choices require review",async()=>{
  const group="project:g-p-"+"0123456789abcdef".repeat(2);
  const source=webSource([{id:"one",title:"Same project with an old URL slug",group}],{hint:null});
  for(const [targets,expected] of [[{[group+"-old-name"]:projectA},projectA],
    [{[group+"-old-name"]:null},""],[{[group+"-old-name"]:projectA,[group]:projectB},"unavailable"]]){
    const f=await fixture({plan:null,web:source,projects:projectRows(),tabs:[{id:17,title:"Source"}]});try{
      await f.storage.set({batchMappings:[{origin:device.origin,user:device.user,source:source.scope,targets:{"*":projectB,...targets}}]});
      const doc=await openWeb(f);checkRow(doc);await mappingsVisible(doc);mapDefault(doc);await mappingsVisible(doc);
      assert.equal(doc.querySelector("#mapping-0").value,expected);
      assert.equal(doc.querySelector("#confirm-import").disabled,expected==="unavailable");assert.equal(f.state.batchPlan,null);
    }finally{f.close();}
  }
});
test("a delayed confirmation cannot select a project after switching Reader account, source, or row choice",async()=>{
  for(const change of ["account","source","selection"]){
    const f=await fixture({...mappingFixture,projects:[projectRows()[1]]}),entered=deferred(),reply=deferred();let pending;
    try{
      await f.choose([0,1]);selectValue(f.w,"mapping-0","create");
      f.backend.confirmProject=async()=>{entered.resolve();return reply.promise;};pending=submitName(f,0);await entered.promise;
      const doc=f.w.document;
      if(change==="account"){
        await f.storage.set({device:{...device,id:projectB,user:"other"}});await until(()=>doc.querySelectorAll("#source-rows input:checked").length===0);
      }else if(change==="source"){
        await showSelection(doc);await doc.querySelector("#back-source").onclick();
        f.w.ReaderLocalArchive.open=async()=>({digest:"different",rows:[{id:"different",title:"Another source",group:"project:known"}]});await f.choose();
      }else selectValue(f.w,"mapping-0",projectB);
      f.backend.projects=projectRows();reply.resolve(projectA);await pending;
      assert.equal(doc.querySelector("#mapping-0")?.value,change==="selection"?projectB:change==="account"?undefined:"unset");assert.equal(f.state.batchPlan,null);
    }finally{reply.resolve(projectA);await pending;f.close();}
  }
});

test("entering Reader destination explicitly looks up only selected source ids and labels updates without importing",async()=>{
  const f=await fixture({plan:null,rows:sourceRows(),sourceLookup:true});
  try{
    f.backend.status=async()=>({conversation_id:iid});
    await f.choose([0,2]);await until(()=>!f.w.document.querySelector("#check-bindings").disabled);
    const button=f.w.document.querySelector("#check-bindings");
    assert.equal(f.requests.some(r=>r.path==="sources/status"),false);await button.onclick();assert.equal(button.disabled,false);
    const sent=f.requests.filter(r=>r.path==="sources/status");
    assert.deepEqual(sent.map(r=>[r.device,r.method,JSON.parse(r.body)]),[
      [device.id,"POST",{source_id:"one"}],[device.id,"POST",{source_id:"three"}]
    ]);
    assert.match(f.w.document.querySelector("#bindings-status").textContent,/Checked 2\/2; 2 saved references/);
    assert.match(f.w.document.querySelector("#confirm-import").textContent,/Update 2 conversations/);
    assert.equal(f.state.rememberedSources,undefined);
    await showSelection(f.w.document);
    assert.equal(f.w.document.querySelectorAll("#source-rows .meta").length,3);
    assert.equal([...f.w.document.querySelectorAll("#source-rows .meta")].filter(n=>n.textContent.includes("Update existing")).length,2);
    assert.equal(f.messages.some(m=>["batch-capture","panel-host"].includes(m.kind)),false);
    assert.deepEqual(f.state.jobs,[]);
  }finally{f.close();}
});

test("a Reader account change invalidates a held saved-reference response and stops the remaining lookups",{timeout:4000},async()=>{
  const f=await fixture({plan:null,rows:sourceRows(),sourceLookup:true}),entered=deferred(),release=deferred();
  let checking;
  try{
    await f.choose([0,1]);await until(()=>!f.w.document.querySelector("#check-bindings").disabled);
    f.requests.length=0;
    f.backend.status=async()=>{entered.resolve();return release.promise;};
    checking=f.w.document.querySelector("#check-bindings").onclick();
    await entered.promise;
    const other={...device,id:"00000000-0000-4000-8000-000000000013",user:"synthetic-other"};
    await f.storage.set({device:other});
    await until(()=>f.requests.some(r=>r.device===other.id&&r.path==="projects"));
    release.resolve({conversation_id:iid});await checking;
    const sent=f.requests.filter(r=>r.path==="sources/status");
    assert.deepEqual(sent.map(r=>[r.device,JSON.parse(r.body)]),[[device.id,{source_id:"one"}]]);
    await until(()=>!f.w.document.querySelector("#check-bindings").disabled);
    assert.equal(f.w.document.querySelector("#bindings-status").textContent,"","old results cannot certify the new account; no automatic disclosure to the replacement account");
    assert.equal(f.messages.some(m=>["batch-capture","panel-host"].includes(m.kind)),false);
    assert.deepEqual(f.state.jobs,[]);
  }finally{release.resolve({conversation_id:iid});await checking?.catch(()=>{});f.close();}
});

test("a deleted Reader destination blocks confirmation instead of silently falling back to unclassified",async()=>{
  const f=await fixture({plan:null,projects:projectRows()});
  try{
    await f.choose();selectValue(f.w,"mapping-0",projectA);
    assert.equal(f.w.document.querySelector("#confirm-import").disabled,false);
    f.backend.projects=projectRows().filter(p=>p.id!==projectA);
    for(let refresh=0;refresh<2;refresh++){
      await f.w.document.querySelector("#reload-projects").onclick();
      const select=f.w.document.querySelector("#mapping-0");
      assert.equal(select.value,"unavailable");
      assert.equal(select.selectedOptions[0].disabled,true);
      assert.match(select.selectedOptions[0].textContent,/Project unavailable/);
      assert.equal(f.w.document.querySelector("#confirm-import").disabled,true);
      f.w.document.querySelector("#confirm-import").click();
      assert.equal(f.state.batchPlan,null);assert.deepEqual(f.state.jobs,[]);
      assert.equal(f.messages.some(m=>["batch-capture","panel-host"].includes(m.kind)),false);
    }
  }finally{f.close();}
});

test("refreshing Reader projects preserves the current per-project mapping and attachment choice without saving the draft",async()=>{
  const rows=[{id:"one",title:"One",group:"project:source-a"},{id:"two",title:"Two",group:"project:source-b"}];
  const f=await fixture({plan:null,rows,projects:projectRows()});
  try{
    await f.choose([0,1]);
    assert.equal(f.w.document.querySelector("#target-mode").value,"groups");
    selectValue(f.w,"mapping-0",projectA);selectValue(f.w,"mapping-1",projectB);
    f.w.document.querySelector("#include-files").checked=false;
    // A changed default or stored mapping is not permission to erase this view's
    // already reviewed choices during a catalogue refresh.
    await f.storage.set({destination:{device:device.id,project:projectB,textOnly:false},
      batchMappings:[{origin:device.origin,user:device.user,source:"same-source",
        targets:{"project:source-a":projectB,"project:source-b":projectA}}]});
    f.backend.projects=[{id:projectB,name:"Synthetic B renamed"},{id:projectA,name:"Synthetic A"}];
    await f.w.document.querySelector("#reload-projects").onclick();
    assert.equal(f.w.document.querySelector("#mapping-0").value,projectA);
    assert.equal(f.w.document.querySelector("#mapping-1").value,projectB);
    assert.match(f.w.document.querySelector("#mapping-1").selectedOptions[0].textContent,/B renamed/);
    assert.equal(f.w.document.querySelector("#target-mode").value,"groups");
    assert.equal(f.w.document.querySelector("#include-files").checked,false);
    assert.equal(f.w.document.querySelector("#remember-mapping"),null,"remembering happens only on explicit submission");
    assert.equal(f.state.rememberedSources,undefined);
    assert.equal(f.w.document.querySelector("#confirm-import").disabled,false);
    assert.equal(f.state.batchPlan,null);assert.deepEqual(f.state.jobs,[]);
    assert.equal(f.requests.some(r=>r.method!=="GET"),false);
    assert.equal(f.w.document.querySelector("#error").textContent,"");
  }finally{f.close();}
});

test("embedded import uses the claimed tab hint and leaves library navigation to the outer workspace",async()=>{
  const f=await fixture({frame:{view:"import",tab:17},search:"?tab=8",tabs:[{id:8,title:"Query tab"},{id:17,title:"Bound tab"}]});
  try{
    const doc=f.w.document,link=doc.querySelector("#library-link");
    assert.equal(doc.querySelector(".center-head").hidden,true);
    assert.equal(link.closest("[hidden]"),doc.querySelector(".center-head"),"no duplicate library action inside the import step bar");
    await until(()=>f.messages.some(m=>m.kind==="batch-discover"));assert.deepEqual(f.messages.filter(m=>m.kind==="batch-discover").map(m=>m.tab),[17]);
    assert.deepEqual(f.created,[]);
    await doc.querySelector("#web-source").onclick();
    assert.match(doc.querySelector("#web-tabs button").textContent,/Bound tab.*Opened from this tab/);
    assert.equal(f.messages.some(m=>m.kind==="batch-capture"),false);
    await doc.querySelector("#resume-plan").onclick();
    assert.equal(link.closest("[hidden]"),doc.querySelector(".center-head"),"step transitions must not restore the removed link");
    assert.equal(link.isConnected,true);
  }finally{f.close();}
});
test("standalone center keeps its header and explicit library new-tab behavior",async()=>{
  const f=await fixture();try{
    assert.equal(f.w.document.querySelector(".center-head").hidden,false);
    await f.w.document.querySelector("#library-link").onclick();
    assert.deepEqual(f.created,[{url:"chrome-extension://"+"a".repeat(32)+"/panel.html"}]);
    assert.deepEqual(f.messages.filter(m=>m.kind!=="batch-tabs"),[]);
  }finally{f.close();}
});
test("switching an embedded import to library and hiding it does not interrupt an active queue or lose its item",async()=>{
  const job={device:device.id,key,active:true,phase:"reading",local:true,batch:old.id};
  const f=await fixture({frame:{view:"import",tab:17},jobs:[job]});let run,timeout;
  try{
    const doc=f.w.document;await doc.querySelector("#resume-plan").onclick();
    const input=doc.querySelector("#resume-file");
    Object.defineProperty(input,"files",{value:[{name:"synthetic.zip"}],configurable:true});await input.onchange();
    let finished=false;run=doc.querySelector("#continue-queue").onclick().then(()=>{finished=true;});
    await until(()=>f.calls.includes("wake"));
    // The outer workspace switches its retained iframe; the embedded step bar
    // deliberately no longer duplicates that library control.
    Object.defineProperty(doc,"visibilityState",{value:"hidden",configurable:true});
    doc.dispatchEvent(new f.w.Event("visibilitychange"));await sleep(80);
    assert.equal(finished,false);assert.equal(f.state.batchPlan.id,old.id);
    assert.equal(f.state.batchPlan.items[0].key,key);assert.deepEqual(f.removed,[]);assert.deepEqual(f.created,[]);
    assert.equal(f.calls.some(p=>p==="build"||p==="panel-host"||p.startsWith("requests/")),false);
    await f.storage.set({jobs:[{...job,iid,active:false,phase:"done",result:{completeness:"complete",action:"created"}}]});
    await Promise.race([run,new Promise((_,reject)=>{timeout=setTimeout(()=>reject(Error("Hidden queue did not observe completion")),2000);})]);
    assert.equal(finished,true);assert.equal(f.state.jobs.length,1);assert.equal(f.state.jobs[0].key,key);
    assert.equal(doc.querySelector("#error").textContent,"");
  }finally{clearTimeout(timeout);f.close();}
});

const webRows=(n=155)=>Array.from({length:n},(_,i)=>({id:"web-"+i,title:"Synthetic "+String(i).padStart(3,"0"),
  group:i===n-1?"unknown":"project:p"+Math.floor(i/55)}));
const webSource=(rows=webRows(),patch={})=>({rows,groups:{"project:p0":"Same name","project:p1":"Same name","project:p2":"Third"},
  scope:"a".repeat(64),catalog:"catalog-1",complete:false,hint:"project:p1",...patch});
async function openWeb(f){
  const doc=f.w.document;await doc.querySelector("#web-source").onclick();
  await doc.querySelector("#web-tabs button").onclick();
  assert.equal(doc.querySelector("#selection-step").hidden,false);return doc;
}
function groupButton(doc,group){return [...doc.querySelectorAll("#project-groups button[data-group]")].find(n=>n.dataset.group===group);}
async function showSelection(doc){if(!doc.querySelector("#source-step").hidden)await doc.querySelector("#back-source").onclick();assert(!doc.querySelector("#selection-step").hidden);}
async function mappingsVisible(doc){await until(()=>!doc.querySelector("#target-step").hidden&&!doc.querySelector("#target-mode").disabled);}
function mapDefault(doc){const n=doc.querySelector("#target-mappings select");if(n?.value==="unset"){n.value="";n.dispatchEvent(new doc.defaultView.Event("change"));}}

function checkRow(doc,index=0){doc.querySelectorAll("#source-rows input")[index].click();}
test("late names patch the same checkbox/page/filter/scroll and selected Reader destination, without a plan mutation",async()=>{
  const web=webSource(undefined,{groups:{},namesRevision:0,evidence:{"project:p1":{source:"missing"}}});
  const f=await fixture({plan:null,web,tabs:[{id:17,title:"Synthetic source"}],projects:[{id:projectA,name:"Manual target"}]});
  try{
    const doc=f.w.document;Object.defineProperty(doc,"visibilityState",{value:"visible",configurable:true});
    let wanted="Discovered",rev=0,callbacks=[];
    const timer=f.w.setTimeout.bind(f.w);
    f.w.setTimeout=(cb,ms,...args)=>{if(ms===350||ms===2200){callbacks.push(cb);return -1;}return timer(cb,ms,...args);};
    const send=f.w.chrome.runtime.sendMessage;f.w.chrome.runtime.sendMessage=async m=>m.kind==="batch-project-names"?
      {catalog:web.catalog,scope:web.scope,groups:{"project:p1":wanted},evidence:{"project:p1":{source:"project-link"}},namesRevision:++rev}:send(m);
    await openWeb(f);doc.querySelector("#source-more").click();checkRow(doc);
    const list=doc.querySelector("#source-rows"),check=list.querySelector("input"),label=list.querySelector("[data-source-label]");
    check.focus();list.scrollTop=37;const page=doc.querySelector("#source-page-status").textContent;
    callbacks.pop()();await until(()=>label.textContent==="Discovered");
    assert.equal(doc.activeElement,check);assert.equal(check.checked,true);assert.equal(check.isConnected,true);assert.equal(list.scrollTop,37);
    assert.equal(doc.querySelector("#source-page-status").textContent,page);assert.equal(doc.querySelector("#source-group").value,"project:p1");
    await mappingsVisible(doc);const select=doc.querySelector("#target-mappings select");select.value=projectA;select.onchange();
    const kept=doc.querySelector("#target-mappings select");kept.focus();wanted="Renamed";callbacks.pop()();
    await until(()=>doc.querySelector("#target-mappings .mapping-row label").textContent==="Renamed");
    assert.equal(kept.value,projectA);assert.equal(kept.isConnected,true);assert.equal(doc.activeElement,kept);assert.equal(f.state.batchPlan,null);
    assert.equal(f.state.batchMappings,undefined);assert.deepEqual(f.state.jobs,[]);
    assert.doesNotMatch(JSON.stringify(f.w.ReaderProjectReport()),/Discovered|Renamed|project:p|catalog-1/);
  }finally{f.close();}
});
test("a background rename out of a compact project search keeps the active accordion, filter, page and focused checked row",async()=>{
  const web=webSource(),f=await fixture({plan:null,web,tabs:[{id:17,title:"Synthetic source"}],wide:false});
  try{
    const d=f.w.document;Object.defineProperty(d,"visibilityState",{value:"visible",configurable:true});
    const timer=f.w.setTimeout.bind(f.w),callbacks=[];
    f.w.setTimeout=(cb,ms,...args)=>{if(ms===350||ms===2200){callbacks.push(cb);return -1;}return timer(cb,ms,...args);};
    const send=f.w.chrome.runtime.sendMessage;f.w.chrome.runtime.sendMessage=m=>m.kind==="batch-project-names"?
      Promise.resolve({catalog:web.catalog,scope:web.scope,groups:{...web.groups,"project:p1":"Updated label"},evidence:{},namesRevision:1}):send(m);
    await openWeb(f);
    const query=d.querySelector("#project-query");query.value="Same name";query.oninput();
    const active=groupButton(d,"project:p1"),neighbor=groupButton(d,"project:p0");
    d.querySelector("#source-more").click();checkRow(d);
    const list=d.querySelector("#source-rows"),box=list.querySelector("input"),pane=d.querySelector("#conversation-pane");
    box.focus();list.scrollTop=29;const page=d.querySelector("#source-page-status").textContent;
    callbacks.pop()();await until(()=>list.querySelector("[data-source-label]").textContent==="Updated label");
    assert.equal(pane.closest("li").dataset.group,"project:p1");assert.equal(d.querySelector("#source-group").value,"project:p1");
    assert.equal(groupButton(d,"project:p1"),active);assert.equal(groupButton(d,"project:p0"),neighbor);
    assert.equal(d.activeElement,box);assert.equal(box.checked,true);assert.equal(list.scrollTop,29);
    assert.equal(query.value,"Same name");assert.equal(d.querySelector("#source-page-status").textContent,page);
    assert.equal(f.state.batchPlan,null);
  }finally{f.close();}
});
test("a missing name has a scoped, reversible alias; the alias is not a destination or a server rename",async()=>{
  const f=await fixture({plan:null,rows:[{id:"a",title:"A",group:"project:p"},{id:"b",title:"B",group:"unclassified"},{id:"c",title:"C",group:"unknown"}]});
  try{
    f.state["reader-project-alias:archive:same-source"]={"project:p":"Unbound legacy name"};
    f.state["reader-project-alias:https://other.example.test:archive:same-source"]={"project:p":"Other instance name"};
    await f.choose([0]);const d=f.w.document;await showSelection(d);
    const button=groupButton(d,"project:p"),alias=button.parentElement.querySelector(".edit-alias"),dialog=d.querySelector("#project-alias");
    assert.doesNotMatch(button.textContent,/Unbound legacy name|Other instance name/);
    dialog.showModal=()=>{dialog.open=true;};dialog.close=()=>{dialog.open=false;};
    alias.click();const field=d.querySelector("#alias-name");field.value="g-p-internal";d.querySelector("#alias-form").dispatchEvent(new f.w.Event("submit",{cancelable:true}));
    assert.equal(field.validity.customError,true);d.querySelector("#alias-cancel").click();alias.click();
    assert.equal(field.validity.customError,false);field.value="Reading notes";d.querySelector("#alias-form").dispatchEvent(new f.w.Event("submit",{cancelable:true}));
    await until(()=>button.textContent.includes("Reading notes"));assert.equal(d.querySelector("#source-rows input").checked,true);
    assert.equal(f.state["reader-project-alias:"+device.origin+":archive:same-source"]["project:p"],"Reading notes");
    assert.notEqual(groupButton(d,"unclassified").querySelector(".project-name").textContent,groupButton(d,"unknown").querySelector(".project-name").textContent);
    await mappingsVisible(d);assert.equal(d.querySelector(".mapping-row label").textContent,"Reading notes");
    assert.equal(d.querySelector(".mapping-row select").value,"unset");assert.equal(f.state.batchPlan,null);
    await showSelection(d);alias.click();field.value="";d.querySelector("#alias-form").dispatchEvent(new f.w.Event("submit",{cancelable:true}));
    await until(()=>!button.textContent.includes("Reading notes"));assert.equal(f.state["reader-project-alias:"+device.origin+":archive:same-source"]["project:p"],undefined);
  }finally{f.close();}
});
test("compact projects collapse separately from selection; expanding to a wide project list retains the exact conversation pane and choice",async()=>{
  const f=await fixture({plan:null,web:webSource(),tabs:[{id:17,title:"Synthetic source"}],wide:false});try{
    const doc=await openWeb(f),button=groupButton(doc,"project:p1"),pane=doc.querySelector("#conversation-pane");
    assert.ok(button);assert.equal(button.getAttribute("aria-expanded"),"true");
    assert.equal(doc.querySelectorAll("#source-rows input:checked").length,0,"project entry is a filter hint, never selection");
    checkRow(doc);assert.match(doc.querySelector("#selected-count").textContent,/1 selected/);
    await button.onclick();assert.equal(pane.hidden,true);assert.equal(button.getAttribute("aria-expanded"),"false");
    await button.onclick();assert.equal(pane.hidden,false);assert.equal(doc.querySelector("#source-rows input").checked,true);
    f.resize(true);assert.equal(pane.parentElement.className,"catalogue-layout");assert.equal(pane.hidden,false);
    assert.equal(groupButton(doc,"project:p1").getAttribute("aria-current"),"true");
    f.resize(false);assert.equal(pane.closest("li").dataset.group,"project:p1");
    assert.equal(doc.querySelectorAll("#conversation-pane").length,1);assert.equal(doc.querySelector("#source-rows input").checked,true);
    assert.deepEqual(f.requests.filter(r=>r.method!=="GET"),[]);assert.equal(f.messages.some(m=>m.kind==="batch-capture"),false);
  }finally{f.close();}
});
test("current discovered range is tri-state and fixed across pages, same-title groups and review-selected removal",async()=>{
  const f=await fixture({plan:null,web:webSource(),tabs:[{id:17,title:"Synthetic source"}]});try{
    const doc=await openWeb(f),all=doc.querySelector('li[data-group="project:p1"] input');
    assert.equal(all.type,"checkbox");assert.equal(all.checked,false);assert.match(all.getAttribute("aria-label"),/55 discovered/);
    checkRow(doc);assert.equal(all.indeterminate,true);assert.equal(all.checked,false);
    all.click();assert.match(doc.querySelector("#selected-count").textContent,/55 selected/);
    doc.querySelector("#source-more").click();assert.equal(doc.querySelectorAll("#source-rows input:checked").length,5);
    await groupButton(doc,"project:p0").onclick();checkRow(doc);
    assert.equal(doc.querySelector("#source-group").value,"project:p0","compact project shortcut must follow the selected project");
    assert.match(doc.querySelector("#selected-count").textContent,/56 selected/);
    doc.querySelector("#selected-count").click();assert.equal(doc.querySelectorAll("#source-rows li").length,50);
    checkRow(doc);assert.match(doc.querySelector("#selected-count").textContent,/55 selected/);
    assert.equal(doc.querySelectorAll("#source-rows li").length,50);
    assert.match(doc.querySelector("#group-label").textContent,/partial directory/);
    assert.match(doc.querySelector("#saved-state-note").textContent,/not checked/);
    assert.doesNotMatch(doc.querySelector("#selection-step").textContent,/Not imported|未导入/);
  }finally{f.close();}
});
test("project checkboxes select only discovered members even for a fabricated complete web catalogue",async()=>{
  const f=await fixture({plan:null,web:webSource(webRows(),{complete:true}),tabs:[{id:17,title:"Synthetic source"}]});try{
    const doc=await openWeb(f),box=doc.querySelector('li[data-group="project:p0"] input');
    assert.ok(box);box.click();assert.match(doc.querySelector("#selected-count").textContent,/55 selected/);
    assert.equal(doc.querySelector("#select-project"),null,"no control may claim complete web-project selection");
    assert.match(doc.querySelector("#group-label").textContent,/partial directory/);
    assert.equal(f.w.ReaderCenterSelection.create({source:f.w.JSON.parse(JSON.stringify({...webSource(webRows(),{complete:true}),kind:"web"}))}).project("project:p0").allowed,false);
    assert.deepEqual(f.requests.filter(r=>r.method!=="GET"),[]);assert.equal(f.messages.some(m=>m.kind==="batch-capture"),false);
  }finally{f.close();}
});
test("web refresh retains surviving selections but reports missing or reassigned rows without selecting newly discovered ones",async()=>{
  const initial=webRows(),f=await fixture({plan:null,web:webSource(initial),tabs:[{id:17,title:"Synthetic source"}]});try{
    const doc=await openWeb(f);checkRow(doc,0);checkRow(doc,1);checkRow(doc,2);
    f.backend.discover=async()=>webSource([...initial.filter(r=>r.id!=="web-56").map(r=>r.id==="web-57"?{...r,group:"unknown"}:r),
      {id:"new",title:"Newly discovered",group:"project:p1"}],{catalog:"catalog-2"});
    await doc.querySelector("#refresh-source").onclick();
    assert.match(doc.querySelector("#selected-count").textContent,/1 selected/);
    assert.match(doc.querySelector("#refresh-status").textContent,/2.*removed/);
    doc.querySelector("#selected-count").click();assert.equal(doc.querySelectorAll("#source-rows li").length,1);
    assert.match(doc.querySelector("#source-rows").textContent,/Synthetic 055/);
    assert.deepEqual(f.requests.filter(r=>r.method!=="GET"),[]);assert.equal(f.state.batchPlan,null);
  }finally{f.close();}
});
test("a changed or unknown workspace refresh preserves the old draft but blocks confirmation; a failed refresh does not become an empty catalogue",async()=>{
  const f=await fixture({plan:null,web:webSource(),tabs:[{id:17,title:"Synthetic source"}]});try{
    const doc=await openWeb(f);checkRow(doc);await mappingsVisible(doc);mapDefault(doc);const before=doc.querySelector("#source-rows").textContent;
    f.backend.discover=async()=>webSource([],{scope:"other"});
    await doc.querySelector("#refresh-source").onclick();
    assert.equal(doc.querySelector("#source-rows").textContent,before);
    assert.match(doc.querySelector("#selected-count").textContent,/1 selected/);
    assert.equal(doc.querySelector("#confirm-import").disabled,true);
    assert.match(doc.querySelector("#error").textContent,/changed/);
    f.backend.discover=async()=>webSource();
    await doc.querySelector("#refresh-source").onclick();assert.equal(doc.querySelector("#confirm-import").disabled,false);
    f.backend.discover=async()=>({error:"source-unavailable"});
    await doc.querySelector("#refresh-source").onclick();
    assert.equal(doc.querySelector("#source-rows").textContent,before);assert.match(doc.querySelector("#selected-count").textContent,/1 selected/);
  }finally{f.close();}
});
test("changing source offers return to the unmodified draft; a late discovery after return cannot replace it",async()=>{
  const f=await fixture({plan:null,web:webSource(),tabs:[{id:17,title:"Synthetic source"}]});let pending;
  const release=deferred();try{
    const doc=await openWeb(f);checkRow(doc);await mappingsVisible(doc);mapDefault(doc);
    await doc.querySelector("#back-source").onclick();assert.equal(doc.querySelector("#source-step").hidden,false);
    assert.equal(doc.querySelector("#back-source").disabled,false);
    f.backend.discover=()=>release.promise;
    await doc.querySelector("#web-source").onclick();pending=doc.querySelector("#web-tabs button").onclick();
    await showSelection(doc);release.resolve(webSource([],{scope:"other"}));await pending;
    assert.equal(doc.querySelector("#selection-step").hidden,false);assert.match(doc.querySelector("#selected-count").textContent,/1 selected/);
    assert.equal(doc.querySelectorAll("#source-rows li").length,50);
  }finally{release.resolve({error:"source-unavailable"});await pending;f.close();}
});
test("project navigation and conversation DOM stay bounded with 3007 source groups and every later project remains reachable",async()=>{
  const rows=Array.from({length:3007},(_,i)=>({id:"r"+i,title:"Synthetic "+i,group:"project:g"+i}));
  const f=await fixture({plan:null,web:webSource(rows,{hint:null}),tabs:[{id:17,title:"Synthetic source"}]});try{
    const doc=await openWeb(f);
    assert.ok(doc.querySelectorAll("#project-groups>li").length<=51);assert.ok(doc.querySelectorAll("#source-group option").length<=52);
    assert.equal(doc.querySelectorAll("#source-rows li").length,50);
    for(let page=0;page<60;page++)await doc.querySelector("#project-next").onclick();
    assert.ok(groupButton(doc,"project:g3006"));await groupButton(doc,"project:g3006").onclick();
    assert.equal(doc.querySelectorAll("#source-rows li").length,1);assert.match(doc.querySelector("#source-rows").textContent,/Synthetic 3006/);
    checkRow(doc);assert.match(doc.querySelector("#selected-count").textContent,/1 selected/);
    assert.ok(doc.querySelectorAll("#project-groups>li").length<=51);
  }finally{f.close();}
});
test("local export project proof remains explicit and target mappings keep both groups after compact navigation",async()=>{
  const rows=[{id:"a",title:"First",group:"project:a"},{id:"b",title:"Second",group:"project:b"},
    {id:"c",title:"Unclassified",group:"unclassified"}];
  const f=await fixture({plan:null,rows,wide:false,archive:{digest:"b".repeat(64),complete:true},projects:projectRows()});try{
    const doc=f.w.document,input=doc.querySelector("#source-file");
    Object.defineProperty(input,"files",{value:[{name:"synthetic.zip"}],configurable:true});await input.onchange();
    assert.equal(doc.querySelector("#refresh-source").hidden,true);
    await groupButton(doc,"project:a").onclick();
    const proof=f.w.ReaderCenterSelection.create({source:f.w.JSON.parse(JSON.stringify({kind:"archive",rows,scope:"b".repeat(64),digest:"b".repeat(64),complete:true}))}).project("project:a");
    assert.equal(proof.allowed,true);doc.querySelector('li[data-group="project:a"] input').click();
    await groupButton(doc,"project:b").onclick();checkRow(doc);await mappingsVisible(doc);
    selectValue(f.w,"mapping-0",projectA);selectValue(f.w,"mapping-1",projectB);
    doc.querySelector("#include-files").checked=false;
    await showSelection(doc);f.resize(true);
    assert.match(doc.querySelector("#selected-count").textContent,/2 selected/);await mappingsVisible(doc);
    assert.equal(doc.querySelector("#mapping-0").value,projectA);assert.equal(doc.querySelector("#mapping-1").value,projectB);
    assert.equal(doc.querySelector("#include-files").checked,false);assert.equal(f.state.batchPlan,null);
  }finally{f.close();}
});
test("same-name project buttons filter by stable identity; unknown membership is not unclassified and scope-unknown stays gated",async()=>{
  const rows=[{id:"a",title:"First",group:"project:p0"},{id:"b",title:"Second",group:"project:p1"},
    {id:"c",title:"Unknown row",group:"unknown"},{id:"d",title:"Unclassified row",group:"unclassified"}];
  const f=await fixture({plan:null,web:webSource(rows,{scope:null}),tabs:[{id:17,title:"Synthetic source"}]});try{
    const doc=await openWeb(f);
    assert.equal(doc.querySelector("#source-group").value,"","unverified project hint must not filter");
    await groupButton(doc,"project:p0").onclick();assert.match(doc.querySelector("#source-rows").textContent,/First/);
    await groupButton(doc,"project:p1").onclick();assert.match(doc.querySelector("#source-rows").textContent,/Second/);
    await groupButton(doc,"unknown").onclick();assert.match(doc.querySelector("#source-rows").textContent,/Unknown row/);
    assert.doesNotMatch(doc.querySelector("#source-rows").textContent,/Unclassified row/);
    checkRow(doc);assert.equal(doc.querySelector("#confirm-import").disabled,true);
    assert.equal(doc.querySelector("#target-step").hidden,true);
    assert.deepEqual(f.requests.filter(r=>r.method!=="GET"),[]);
  }finally{f.close();}
});
test("the last explicitly chosen source wins when two discoveries finish out of order",async()=>{
  const f=await fixture({plan:null,tabs:[{id:1,title:"First tab"},{id:2,title:"Second tab"}]});
  const a=deferred(),b=deferred();let first,second;
  try{
    const doc=f.w.document;f.backend.discover=m=>m.tab===1?a.promise:b.promise;
    await doc.querySelector("#web-source").onclick();const choices=doc.querySelectorAll("#web-tabs button");
    first=choices[0].onclick();second=choices[1].onclick();
    b.resolve(webSource([{id:"b",title:"Second chosen source",group:"unknown"}]));await second;
    a.resolve(webSource([{id:"a",title:"First stale source",group:"unknown"}]));await first;
    assert.match(doc.querySelector("#source-rows").textContent,/Second chosen source/);
    assert.doesNotMatch(doc.querySelector("#source-rows").textContent,/First stale source/);assert.equal(f.state.batchPlan,null);
  }finally{a.resolve({error:"source-unavailable"});b.resolve({error:"source-unavailable"});await first;await second;f.close();}
});
test("Reader account changes invalidate a held source refresh without replacing the draft or issuing any import",async()=>{
  const f=await fixture({plan:null,web:webSource(),tabs:[{id:17,title:"Synthetic source"}]}),release=deferred();let pending;
  try{
    const doc=await openWeb(f);checkRow(doc);await mappingsVisible(doc);mapDefault(doc);f.backend.discover=()=>release.promise;
    pending=doc.querySelector("#refresh-source").onclick();assert.equal(doc.querySelector("#confirm-import").disabled,true);
    await f.storage.set({device:{...device,id:"other-device",user:"other-user"}});
    release.resolve(webSource([]));await pending;
    assert.match(doc.querySelector("#selected-count").textContent,/0 selected/);
    assert.equal(doc.querySelectorAll("#source-rows li").length,50);
    assert.equal(doc.querySelector("#refresh-source").disabled,false);assert.equal(f.state.batchPlan,null);
    assert.equal(doc.querySelector("#confirm-import").disabled,true,"cancelled verification must not permit a stale draft to continue");
    assert.match(doc.querySelector("#refresh-status").textContent,/cancelled/i);
    assert.doesNotMatch(doc.querySelector("#refresh-status").textContent,/Rechecking/);
    assert.equal(f.messages.some(m=>["batch-capture","panel-host"].includes(m.kind)),false);
  }finally{release.resolve({error:"source-unavailable"});await pending;f.close();}
});
test("returning to a draft after cancelling its refresh keeps selections but requires source verification again",async()=>{
  const f=await fixture({plan:null,web:webSource(),tabs:[{id:17,title:"Synthetic source"}]}),release=deferred();let pending;
  try{
    const doc=await openWeb(f);checkRow(doc);await mappingsVisible(doc);mapDefault(doc);f.backend.discover=()=>release.promise;
    pending=doc.querySelector("#refresh-source").onclick();
    await doc.querySelector("#back-source").onclick();await showSelection(doc);
    release.resolve(webSource([]));await pending;
    assert.match(doc.querySelector("#selected-count").textContent,/1 selected/);
    assert.equal(doc.querySelectorAll("#source-rows li").length,50);
    assert.equal(doc.querySelector("#confirm-import").disabled,true);
    assert.match(doc.querySelector("#refresh-status").textContent,/cancelled/i);
    f.backend.discover=async()=>webSource();await doc.querySelector("#refresh-source").onclick();
    assert.equal(doc.querySelector("#confirm-import").disabled,false);
    assert.match(doc.querySelector("#selected-count").textContent,/1 selected/);
    assert.equal(f.state.batchPlan,null);
  }finally{release.resolve({error:"source-unavailable"});await pending;f.close();}
});
test("resizing the selection keeps focused checkbox and changing pages leaves a keyboard-reachable project control",async()=>{
  const rows=Array.from({length:60},(_,i)=>({id:"r"+i,title:"Synthetic "+i,group:"project:g"+i}));
  const f=await fixture({plan:null,web:webSource(rows,{hint:null}),wide:true,tabs:[{id:17,title:"Synthetic source"}]});try{
    const doc=await openWeb(f),check=doc.querySelector("#source-rows input");check.focus();
    f.resize(false);assert.equal(doc.activeElement,check);f.resize(true);assert.equal(doc.activeElement,check);
    await doc.querySelector("#project-next").onclick();
    assert.equal(doc.activeElement,groupButton(doc,""));
    await groupButton(doc,"project:g59").onclick();checkRow(doc);
    await doc.querySelector("#project-prev").onclick();f.resize(false);
    assert.equal(doc.querySelector("#conversation-pane").closest("li").dataset.group,"project:g59");
    assert.equal(doc.querySelector("#source-rows input").checked,true);
  }finally{f.close();}
});
test("single workspace gates first destination, keeps selection/focus and never submits on disclosure",async()=>{
 const f=await fixture({plan:null,web:webSource(),tabs:[{id:17,title:"Source"}]});try{const doc=await openWeb(f);
 assert(!doc.querySelector("#steps"));assert(!doc.querySelector("#to-target"));assert(doc.querySelector("#target-step").hidden);
 const check=doc.querySelector("#source-rows input");check.focus();check.click();await mappingsVisible(doc);
 assert.equal(doc.activeElement,check);assert(doc.querySelector("#confirm-import").disabled);mapDefault(doc);assert(!doc.querySelector("#confirm-import").disabled);
 await doc.querySelector("#back-source").onclick();await showSelection(doc);assert(check.isConnected&&check.checked);assert(!doc.querySelector("#selection-step").hidden);
 assert.equal(f.state.batchPlan,null);assert.deepEqual(f.state.jobs,[]);assert(!f.calls.some(p=>["build","batch-capture","panel-host"].includes(p)));
 }finally{f.close();}});
test("compact import header removes the marked block and puts scoped selection on the project right",async()=>{
  const f=await fixture({plan:null,frame:{view:"import",tab:17},web:webSource(),tabs:[{id:17,title:"Synthetic source"}]});try{
    const doc=await openWeb(f);
    for(const id of ["source-label","source-query","selection-view","selection-more","select-visible","source-status","account"])
      assert.equal(doc.getElementById(id),null,id);
    assert.equal(doc.querySelector("#library-link").closest("[hidden]")?.className,"center-head");
    for(const id of ["refresh-source","back-source","selected-count"])
      assert.equal(doc.getElementById(id).closest("#step-tools")?.id,"step-tools",id);
    const line=groupButton(doc,"project:p1").parentElement;
    assert.equal(line.lastElementChild.className,"project-select");
    checkRow(doc);assert.equal(line.querySelector("input").indeterminate,true);
    line.querySelector("input").click();assert.equal(line.querySelector("input").checked,true);
    assert.match(doc.querySelector("#selected-count").textContent,/55 selected/);
    assert.match(doc.querySelector("#group-label").textContent,/partial directory/);
    doc.querySelector("#selected-count").click();
    assert.equal(doc.querySelector("#selected-count").getAttribute("aria-pressed"),"true");
    assert.equal(doc.querySelectorAll("#source-rows li").length,50);
    checkRow(doc);assert.match(doc.querySelector("#selected-count").textContent,/54 selected/);
  }finally{f.close();}
});
test("a late lookup after step navigation cannot update the previous target or create remembered mappings",async()=>{
  const f=await fixture({plan:null,rows:sourceRows(),sourceLookup:true}),reply=deferred(),entered=deferred();let pending;
  try{
    await f.choose([0]);await until(()=>!f.w.document.querySelector("#check-bindings").disabled);
    const doc=f.w.document;await showSelection(doc);
    f.backend.status=async()=>{entered.resolve();return reply.promise;};
    pending=doc.querySelector("#confirm-import").onclick();await entered.promise;await doc.querySelector("#back-source").onclick();await showSelection(doc);
    reply.resolve({conversation_id:iid});await pending;
    assert.equal(doc.querySelector("#selection-step").hidden,false);assert.equal(doc.querySelector("#source-rows input").checked,true);
    assert.doesNotMatch(doc.querySelector("#source-rows .meta").textContent,/Update existing/);
    assert.equal(f.state.batchPlan,null);assert.equal(f.state.batchMappings,undefined);assert.equal(f.state.rememberedSources,undefined);
    assert.equal(doc.querySelector("#error").textContent,"");
  }finally{reply.resolve({conversation_id:iid});await pending;f.close();}
});
test("updates retain the original project without requiring a stale new-import destination",async()=>{
  const f=await fixture({plan:null,rows:sourceRows(),sourceLookup:true,projects:projectRows()});try{
    const doc=f.w.document;
    await f.storage.set({batchMappings:[{origin:device.origin,user:device.user,source:"same-source",targets:{unknown:projectA}}]});
    f.backend.status=async()=>({conversation_id:iid});
    await f.choose([0]);await until(()=>!doc.querySelector("#check-bindings").disabled);await doc.querySelector("#check-bindings").onclick();
    assert.equal(doc.querySelectorAll("#target-mappings .mapping-row").length,0);
    assert.match(doc.querySelector("#confirm-import").textContent,/Update 1/);
    f.backend.projects=[];await doc.querySelector("#reload-projects").onclick();
    assert.equal(doc.querySelector("#confirm-import").disabled,false);
    const send=f.w.chrome.runtime.sendMessage;
    f.w.chrome.runtime.sendMessage=async m=>{
      const r=await send(m);
      if(m.kind==="panel-host")await f.storage.set({jobs:f.state.jobs.map(j=>({...j,iid,active:false,packageReady:false,phase:"done"}))});
      return r;
    };
    await doc.querySelector("#confirm-import").onclick();
    assert.equal(f.state.batchPlan.items[0].project,null,"no new-project retargeting is encoded for a verified existing group");
    assert.deepEqual(f.state.batchMappings[0].targets,{unknown:projectA},"update is not a new destination choice");
    assert.deepEqual(f.state.rememberedSources,["one"]);
  }finally{f.close();}
});
test("opening task step is read-only; draft navigation during a running queue never overwrites its plan",async()=>{
  const job={device:device.id,key,active:true,phase:"reading",local:true,batch:old.id},f=await fixture({jobs:[job]});let run;
  try{
    await f.choose();const doc=f.w.document;f.calls.length=0;
    await doc.querySelector("#tasks-toggle").onclick();
    assert.equal(f.calls.includes("wake"),false,"opening task results is not resuming a queue");
    run=doc.querySelector("#continue-queue").onclick();await until(()=>f.calls.includes("wake"));await sleep(30);
    await doc.querySelector("#back-source").onclick();await showSelection(doc);await mappingsVisible(doc);
    assert.equal(doc.querySelector("#target-step").hidden,false);assert.equal(f.state.batchPlan.id,old.id);
    await f.storage.set({jobs:[{...job,iid,active:false,phase:"done"}]});await run;
    assert.equal(doc.querySelector("#tasks-toggle").disabled,false);assert.equal(doc.querySelector("#back-source").disabled,false);
    assert.equal(f.calls.includes("build"),false);
  }finally{if(run){await f.storage.set({jobs:[{...job,iid,active:false,phase:"done"}]});await run;}f.close();}
});
test("a memory-write failure after accepting a plan leaves the task recoverable, not a duplicate confirmation form",async()=>{
  const f=await fixture({plan:null});try{
    await f.choose();f.w.ReaderClient.rememberSources=async()=>{throw Error("storage-full");};
    await f.w.document.querySelector("#confirm-import").onclick();
    assert.equal(f.w.document.querySelector("#selection-step").hidden,false);assert.equal(f.w.document.querySelector("#confirm-import").disabled,true);
    assert.equal(f.state.batchPlan.items.length,1);assert.equal(f.state.batchPlan.items[0].id,"one");
    assert.equal(f.calls.includes("build"),false);assert.match(f.w.document.querySelector("#error").textContent,/temporary storage/);
    await f.w.document.querySelector("#tasks-toggle").onclick();assert.equal(f.w.document.querySelector("#continue-queue").disabled,false);
  }finally{f.close();}
});

test("five selected rows including two orphaned choices retain their keys, build once, reach five final receipts, and keep the selection",async()=>{
 const rows=['a','b','c','d','e'].map(id=>({id,title:id,group:'unknown'}));
 const p={...structuredClone(old),items:rows.slice(0,2).map((r,i)=>({...r,project:null,key: i?crypto.randomUUID():key,cancelled:false}))};
 const built=[],sent=[],gate=deferred();const f=await fixture({plan:p,rows,archive:{build:async id=>{built.push(id);if(built.length===1)await gate.promise;return {file:{size:10},sha256:'a'.repeat(64),partial:false,losses:{}};}}});
 const d=f.w.document,send=f.w.chrome.runtime.sendMessage;let run;
 try{f.w.chrome.runtime.sendMessage=async m=>{const reply=await send(m);if(m.kind==='panel-host'&&m.op==='check'){sent.push(m.key);const jobs=structuredClone(f.state.jobs),j=jobs.find(v=>v.key===m.key);Object.assign(j,{iid:crypto.randomUUID(),cid:crypto.randomUUID(),phase:'done',active:false,packageReady:false,result:{completeness:'complete',action:'created'}});await f.storage.set({jobs});}return reply;};
 await f.choose([0,1,2,3,4]);run=d.querySelector('#confirm-import').onclick();await until(()=>built.length>0);
 assert.equal(d.querySelector('#selection-step').hidden,false,'selection during an actual pending source read');assert.equal(d.querySelector('#tasks-step').hidden,true);assert.equal(d.querySelectorAll('#source-rows input:checked').length,5);gate.resolve();await run;
 assert.deepEqual(built,rows.map(r=>r.id));assert.equal(new Set(sent).size,5);assert.equal(sent.length,5);assert.deepEqual(sent.slice(0,2),p.items.map(x=>x.key));assert.equal(f.state.jobs.filter(j=>j.phase==='done'&&j.cid).length,5);assert.equal(f.state.batchPlan.items.filter(x=>x.skipped).length,0);
 }finally{gate.resolve();await run;f.close();}
});

test("an accepted job is observed across confirmations, and an ambiguous receipt isolates only its row",async()=>{
 const rows=['a','b'].map(id=>({id,title:id,group:'unknown'}));const p={...structuredClone(old),items:[{...rows[0],project:null,key,cancelled:false}]};const f=await fixture({plan:p,rows});
 try{const request=f.w.ReaderClient.request;f.w.ReaderClient.request=async(d,path,...args)=>path==='requests/'+key?{json:async()=>({})}:request(d,path,...args);await f.choose([0,1]);await f.w.document.querySelector('#confirm-import').onclick();
 assert.equal(f.state.jobs.find(j=>j.key===key).phase,'upload-unknown');const [,b]=f.state.batchPlan.items;assert.ok(f.state.jobs.find(j=>j.key===b.key)?.packageReady);assert.equal(f.messages.filter(m=>m.kind==='panel-host'&&m.key===key).length,0);assert.equal(f.calls.filter(c=>c==='build').length,1);
 }finally{f.close();}
});
test("the second confirmed batch waits behind the upload without switching or rebuilding the first source",async()=>{
 const rows=['a','b'].map(id=>({id,title:id,group:'unknown'})),gate=deferred(),built=[];const f=await fixture({plan:null,rows,archive:{build:async id=>{built.push(id);if(id==='a')await gate.promise;return {file:{size:12},sha256:'a'.repeat(64),partial:false,losses:{}};}}});const doc=f.w.document;let first,second;
 try{await f.choose([0]);first=doc.querySelector('#confirm-import').onclick();await until(()=>built.includes('a'));const checks=doc.querySelectorAll('#source-rows input');checks[0].click();checks[1].click();checks[1].focus();const node=checks[1];doc.querySelector('#source-rows').scrollTop=17;await mappingsVisible(doc);second=doc.querySelector('#confirm-import').onclick();await until(()=>f.state.batchPlan.items[0].id==='b');assert.equal(doc.querySelector('#selection-step').hidden,false);assert.deepEqual(built,['a']);assert.equal(doc.activeElement,node);assert.equal(doc.querySelector('#source-rows').scrollTop,17);gate.resolve();await Promise.all([first,second]);assert.deepEqual(built,['a','b']);assert.equal(f.state.jobs.length,2);assert.equal(new Set(f.state.jobs.map(j=>j.batch)).size,2);
 }finally{gate.resolve();await Promise.all([first,second]);f.close();}
});

test('one click submits only explicitly mapped and proven existing groups; unresolved selection and search survive',async()=>{
 const rows=['new','waiting','bound'].map(id=>({id,title:'Synthetic '+id,group:'project:'+id}));const f=await fixture({plan:null,sourceLookup:true,rows,projects:projectRows()});try{
 const doc=f.w.document;f.backend.status=async(_d,p)=>({conversation_id:p.source_id==='bound'?iid:null});await f.choose([0,1,2]);assert.equal(f.requests.filter(x=>x.path==='sources/status').length,0);
 selectValue(f.w,'mapping-0',projectA);const filter=doc.querySelector('#chat-query');filter.value='waiting';filter.dispatchEvent(new f.w.Event('input'));
 const action=doc.querySelector('#confirm-import');await Promise.all([action.onclick(),action.onclick()]);
 assert.deepEqual(f.state.batchPlan.items.map(i=>[i.id,i.project,i.existing||null]),[['new',projectA,null],['bound',null,iid]]);assert.equal(f.requests.filter(x=>x.path==='sources/status').length,3);assert.equal(f.state.batchMappings[0].targets['project:new'],projectA);assert(!Object.hasOwn(f.state.batchMappings[0].targets,'project:waiting'));
 assert.equal(filter.value,'waiting');assert.equal(doc.querySelector('#source-rows input').checked,true);assert(doc.querySelector('#tasks-step').hidden);assert.equal(doc.querySelector('#target-mappings [data-group="project:waiting"] select').value,'unset');
 }finally{f.close();}});

test("inline project management returns to destinations without losing selection or opening a tab",async()=>{
  const f=await fixture({plan:null,projects:projectRows()});try{
    f.backend.projectManagement=true;await f.choose();const d=f.w.document;
    const checked=()=>[...d.querySelectorAll("#source-rows input:checked")].length;
    const before=checked();assert(before>0);
    d.querySelector("#destination-summary").click();await d.querySelector("#new-project").onclick();
    assert.equal(d.querySelector("#project-manager").hidden,false);assert.equal(d.querySelector("#mapping-body").hidden,true);
    assert.match(d.querySelector("#project-manager").textContent,/Authorize project management/);assert.equal(f.created.length,0);
    d.dispatchEvent(new f.w.KeyboardEvent("keydown",{key:"Escape",bubbles:true}));
    assert.equal(d.querySelector("#mapping-body").hidden,false);assert.equal(d.querySelector("#destination-options").hidden,false);
    assert.equal(checked(),before);assert.equal(f.state.batchPlan,null);assert.equal(f.calls.includes("build"),false);
    assert.equal(d.activeElement.id,"new-project");
  }finally{f.close();}
});
