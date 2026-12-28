// Actual extension panel scripts, synthetic HTTP and DOM. Not a rendering test.
const test=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {JSDOM}=require("jsdom");
const dir=path.join(__dirname,"../reader"),pid="00000000-0000-4000-8000-000000000001";
test("only the browser manages private window access",()=>{
  for(const surface of ["panel","center"]){
    const source=["html","js"].map(ext=>fs.readFileSync(path.join(dir,`${surface}.${ext}`),"utf8")).join("\n");
    assert.doesNotMatch(source,/isAllowedIncognitoAccess|private-(?:notice|access|manage|help)|:\/\/extensions\/\?id=/);
  }
});
async function settle(check){for(let i=0;i<80;i++){if(check())return;await new Promise(r=>setTimeout(r,5));}assert.ok(check());}
async function fixture(account={},capabilities={},sites){
  const dom=new JSDOM(fs.readFileSync(path.join(dir,"panel.html"),"utf8"),{url:"https://extension.example.test/panel.html",runScripts:"outside-only",pretendToBeVisual:true}),w=dom.window;
  const device=account===null?null:{id:"device",user:"synthetic-user",name:"Test",origin:"https://reader.example.test",...account};
  const saved={device,destination:{device:"device",project:null}};
  const items=[{id:"00000000-0000-4000-8000-000000000002",title:"Example",project_id:pid,project_name:pid}];
  const storage={async get(keys){return Object.fromEntries((Array.isArray(keys)?keys:[keys]).map(k=>[k,saved[k]]));},async set(p){Object.assign(saved,p);},async remove(k){delete saved[k];}};
  w.READER_ORIGIN="https://reader.example.test"; w.setInterval=()=>0;
  if(sites)w.READER_SITES=sites;
  const matches=w.Element.prototype.matches;
  w.Element.prototype.matches=function(s){return s===":popover-open"?false:matches.call(this,s);};
  w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
  w.HTMLDialogElement.prototype.close=function(){this.open=false;};
  w.navigator.locks={request:async(_name,fn)=>fn()};
  const requests=[];
  w.ReaderClient={trust:Promise.resolve(),pair:async()=>null,request:async(d,p)=>{
    requests.push(p);
    return {json:async()=>p==="capabilities"?{capture:true,catalog_names:true,context_settings:true,...capabilities}:
      p==="projects"?[{id:pid,name:pid}]:p==="context/options"?{attachments:"include",continuation:"auto"}:{items,has_more:false}};
  }};
  let onChanged;
  w.chrome={runtime:{getURL:f=>"chrome-extension://test/"+f,getManifest:()=>({version:"0.3.24"}),sendMessage:async()=>({ok:true})},
    storage:{local:storage,onChanged:{addListener(listener){onChanged=listener;}}}};
  w.ReaderStore=w.chrome.storage;
  w.eval(["routes.js","glyphs.js","progress.js","panel-export.js","panel-jobs.js","panel.js"]
    .map(n=>fs.readFileSync(path.join(dir,n),"utf8")).join("\n"));
  try{await settle(()=>device?w.document.querySelector("#rows").children.length===1:!w.document.querySelector("#settings-label").hidden);}
  catch(e){const message=w.document.querySelector("#boot-status").textContent+" "+w.document.querySelector("#status").textContent;w.close();throw Error(message,{cause:e});}
  return {w,items,saved,requests,changed:(...args)=>onChanged(...args),close:()=>w.close()};
}
test("selected-message receipts distinguish new conversations, partial content and normal appends",async()=>{
  const f=await fixture();
  try{
    const job={mode:"append",phase:"append-complete",appendResult:{created:true,added:1,skipped:0,partial:false}};
    assert.equal(f.w.jobLabel(job),"Conversation created · 1 message");
    assert.equal(f.w.warn(job),false);
    job.appendResult.partial=true;
    assert.equal(f.w.jobLabel(job),"Conversation created · 1 message · partial content");
    assert.equal(f.w.warn(job),true);
    job.appendResult={added:3,skipped:2,partial:false};
    assert.equal(f.w.jobLabel(job),"Appended 3 · skipped 2");
  }finally{f.close();}
});
test("site editing stays inline, restores focus on Escape and cannot follow a changed account",async()=>{
  const f=await fixture({}, {}, ["https://reader.example.test","https://alias.test"]);
  const {w}=f,d=w.document,$=id=>d.getElementById(id),ed=$("instance-input"),calls=[];
  try{
    $("settings-label").click();
    assert.equal($("settings-instance").disabled,false);
    assert.equal($("instance-form").hidden,true);
    $("settings-instance").click();
    assert.equal(d.activeElement,ed);
    assert.equal(ed.value,"reader.example.test");
    assert.deepEqual(Array.from($("instance-sites").options,o=>o.value),["reader.example.test","alias.test"]);
    ed.dispatchEvent(new w.KeyboardEvent("keydown",{key:"Escape",bubbles:true,cancelable:true}));
    assert.equal(d.activeElement,$("settings-instance"));
    assert.equal($("instance-form").hidden,true);
    $("settings-instance").click();
    w.ReaderClient.changeSite=async(value,owner)=>{
      calls.push([value,owner]);if(value==="busy.test")throw Error("site-busy");return false;
    };
    ed.value="busy.test";$("instance-save").click();
    await settle(()=>!$("instance-save").disabled);
    assert.match($("instance-note").textContent,/pending tasks/);
    assert.equal(d.activeElement,ed);
    f.saved.device={...f.saved.device,id:"replacement"};
    f.changed({device:{newValue:f.saved.device}},"local");
    await new Promise(r=>setImmediate(r));
    ed.value="alias.test";$("instance-form").requestSubmit();
    await settle(()=>$("instance-form").hidden);
    assert.deepEqual(calls,[["busy.test","device"],["alias.test","device"]]);
  }finally{f.close();}
});
test("distribution is a paired settings-only GET; newer numeric versions link only to this Reader's manual installer",async()=>{
  const f=await fixture(),{w}=f,d=w.document,link=d.getElementById("distribution-update"),settings=d.getElementById("settings");
  try{
    assert.ok(!f.requests.includes("distribution"));assert.ok(link.hidden&&!link.hasAttribute("href"));
    const original=w.ReaderClient.request;let value,calls=0;
    w.ReaderClient.request=async(id,path,opts)=>{
      if(path!=="distribution")return original(id,path,opts);
      calls++;assert.equal(id,f.saved.device.id);assert.equal(opts?.method||"GET","GET");
      if(value instanceof Error)throw value;
      return {json:async()=>value};
    };
    for(const [reply,show] of [
      [{version:"0.10.1",stale:false,url:"https://elsewhere.test/install"},true],
      [{version:"0.3.24.1",stale:true},true],
      ...["0.3.9","0.3.24","0.3.24.0","0.03.25","0.3.25-beta","65536.0","1.0.0.0.1",null].map(version=>[{version,stale:false},false]),
      [{version:"0.4",stale:"false"},false],[Object.assign(Error(),{status:404}),false],[TypeError("offline"),false],
    ]){
      value=reply;const before=calls;d.getElementById("settings-label").click();await settle(()=>calls===before+1);
      await new Promise(r=>setImmediate(r));
      assert.equal(link.hidden,!show);assert.equal(link.getAttribute("href"),show?w.READER_ORIGIN+"/extension/devices#install":null);
      if(show)assert.equal(link.textContent,"View extension update "+reply.version);
      assert.equal(settings.open,true);assert.equal(settings.querySelector(".dialog-error"),null);settings.close();
    }
  }finally{f.close();}
});
test("no update check for an unpaired profile; a delayed older settings read cannot restore a link",async()=>{
  const unpaired=await fixture(null);try{
    const d=unpaired.w.document;
    assert.equal(d.querySelector("#instance"),null,"ordinary instance text must be removed, not hidden");
    assert.equal(d.querySelector("#pair").textContent.includes("reader.example.test"),false);
    assert.equal(d.querySelector("#settings-instance").textContent,"reader.example.test");
    assert.equal(d.querySelector("#settings-instance").disabled,true);
    assert.equal(d.querySelector("#pair-reader").href,"https://reader.example.test/extension/devices");
    assert.equal(d.querySelector("#connect").textContent,"Connect to Reader");
    unpaired.w.document.getElementById("settings-label").click();await new Promise(r=>setImmediate(r));
    assert.ok(!unpaired.requests.includes("distribution"));assert.ok(unpaired.w.document.getElementById("distribution-update").hidden);
  }finally{unpaired.close();}
  const f=await fixture(),{w}=f,d=w.document,lookup=Promise.withResolvers();try{
    const original=w.ReaderClient.request;let reads=0;
    w.ReaderClient.request=(id,path,opts)=>path!=="distribution"?original(id,path,opts):
      ++reads===1?lookup.promise:{json:async()=>({version:"0.3.24",stale:false})};
    const open=()=>d.getElementById("settings-label").click();open();await settle(()=>reads===1);
    d.getElementById("settings").close();open();await settle(()=>reads===2);
    lookup.resolve({json:async()=>({version:"9.0",stale:false})});await new Promise(r=>setImmediate(r));
    assert.ok(d.getElementById("distribution-update").hidden);
  }finally{f.close();}
});
test("a settings reply from a previous instance cannot show its version even when device and user IDs match",async()=>{
  const f=await fixture(),{w,saved}=f,d=w.document,lookup=Promise.withResolvers();try{
    const original=w.ReaderClient.request;let started=false;
    w.ReaderClient.request=(id,path,opts)=>{
      if(path!=="distribution")return original(id,path,opts);
      started=true;return lookup.promise;
    };
    d.getElementById("settings-label").click();await settle(()=>started);
    const prior=saved.device;saved.device={...prior,origin:"https://other.example.test"};
    f.changed({device:{oldValue:prior,newValue:saved.device}},"local");
    lookup.resolve({json:async()=>({version:"9.0",stale:false})});await new Promise(r=>setImmediate(r));
    assert.ok(d.getElementById("distribution-update").hidden);
    assert.equal(d.getElementById("distribution-update").hasAttribute("href"),false);
  }finally{f.close();}
});
test("popup: closing an unsaved preferences draft restores the effective value on reopening",async()=>{
  const f=await fixture();try{
    const d=f.w.document;d.querySelector("#settings-label").onclick();
    d.querySelector("#text-only").checked=true;
    d.querySelector("#text-only").dispatchEvent(new f.w.Event("change",{bubbles:true}));
    d.querySelector("#settings").close();d.querySelector("#settings-label").onclick();
    await settle(()=>d.querySelector("#text-only").checked===false);
    assert.ok(!f.saved.destination.textOnly);await new Promise(r=>setTimeout(r,10));
  }finally{f.close();}
});
test("popup: suspension closes transient settings and history without changing preferences",async()=>{
  const f=await fixture();try{
    const d=f.w.document;d.querySelector("#settings-label").onclick();
    f.w.dispatchEvent(new f.w.CustomEvent("reader-surface-state",{detail:{active:false}}));
    assert.equal(d.querySelector("#settings").open,false);
    assert.equal(d.querySelector("#history").open,false);
    assert.equal(f.saved.destination.project,null);await new Promise(r=>setTimeout(r,10));
  }finally{f.close();}
});
test("popup: save commits the complete preferences group once and reopening shows effective values",async()=>{
  const f=await fixture();try{
    const {w,saved}=f,d=w.document;d.querySelector("#settings-label").onclick();await new Promise(r=>setTimeout(r,10));
    d.querySelector("#text-only").checked=true;d.querySelector("#share-label").checked=true;d.querySelector("#target").value=pid;
    d.querySelector("#text-only").dispatchEvent(new w.Event("change",{bubbles:true}));
    assert.equal(d.querySelector("#preferences-status").textContent,"Unsaved changes");
    d.querySelector("#dest").dispatchEvent(new w.Event("submit",{cancelable:true}));await settle(()=>saved.destination.textOnly);
    assert.equal(saved.destination.project,pid);assert.equal(saved.destination.showName,true);
    assert.equal(d.querySelector("#preferences-status").textContent,"Saved");
    d.querySelector("#settings").close();d.querySelector("#settings-label").onclick();await new Promise(r=>setTimeout(r,10));
    assert.equal(d.querySelector("#text-only").checked,true);assert.equal(d.querySelector("#target").value,pid);
    assert.equal(f.requests.some(p=>p.startsWith("imports")),false);
  }finally{f.close();}
});
test("popup: reactivation refreshes the catalog while retaining filter and focus",async()=>{
  const f=await fixture();try{
    const d=f.w.document;d.querySelector("#filter").value=pid;d.querySelector("#filter").onchange();
    await settle(()=>f.requests.some(p=>p.includes("project_id="))&&!d.querySelector("#rows").hasAttribute("aria-busy"));
    f.items.push({...f.items[0],id:"00000000-0000-4000-8000-000000000003",title:"Newly saved"});
    d.querySelector("#q").focus();
    f.w.dispatchEvent(new f.w.CustomEvent("reader-surface-state",{detail:{active:false}}));
    f.w.dispatchEvent(new f.w.CustomEvent("reader-surface-state",{detail:{active:true}}));
    await settle(()=>d.querySelectorAll("#rows li").length===2);
    assert.equal(d.querySelector("#filter").value,pid);assert.equal(d.activeElement.id,"q");
  }finally{f.close();}
});
test("popup: a warm switch rechecks remotely without replacing unchanged catalog rows",async()=>{
  const f=await fixture();try{
    const d=f.w.document,row=d.querySelector("#rows li"),count=f.requests.length;
    d.querySelector("#catalog-scroll").scrollTop=37;row.querySelector(".row-title").focus();
    f.w.dispatchEvent(new f.w.CustomEvent("reader-surface-state",{detail:{active:false}}));
    f.w.dispatchEvent(new f.w.CustomEvent("reader-surface-state",{detail:{active:true}}));
    await settle(()=>f.requests.length>count&&!d.querySelector("#rows").hasAttribute("aria-busy"));
    assert.equal(d.querySelector("#rows li"),row,"unchanged remote results must retain their actual nodes");
    assert.equal(d.activeElement,row.querySelector(".row-title"));
    assert.equal(d.querySelector("#catalog-scroll").scrollTop,37);
  }finally{f.close();}
});
test("popup: lookup permission can be saved without enabling unavailable capture or changing its destination",async()=>{
  const f=await fixture({}, {capture:false,source_lookup:true});try{
    const d=f.w.document,previous={...f.saved.destination};d.querySelector("#settings-label").click();await new Promise(r=>setTimeout(r,10));
    assert.equal(d.querySelector("#target").disabled,true);assert.equal(d.querySelector("#choose").disabled,false);
    d.querySelector("#source-lookup").checked=true;d.querySelector("#source-lookup").dispatchEvent(new f.w.Event("change",{bubbles:true}));
    assert.equal(f.saved.sourceLookupDevice,undefined);
    d.querySelector("#dest").dispatchEvent(new f.w.Event("submit",{cancelable:true}));await settle(()=>f.saved.sourceLookupDevice==="device");
    assert.deepEqual(f.saved.destination,previous);assert.equal(d.querySelector("#preferences-status").textContent,"Saved");
  }finally{f.close();}
});
test("settings show only the verified email; same-device grant refresh updates it without losing the current form",async()=>{
  const f=await fixture({name:"Administrator",email:"reader@example.test"});try{
    const d=f.w.document;assert.equal(d.querySelector("#identity").textContent,"reader@example.test");
    assert.equal(d.querySelector("#settings-instance").textContent,"reader.example.test");
    d.querySelector("#text-only").checked=true;
    f.changed({device:{newValue:{...f.saved.device,email:"renamed@example.test"}}},"local");
    assert.equal(d.querySelector("#identity").textContent,"renamed@example.test");
    assert.equal(d.querySelector("#text-only").checked,true);
    assert.ok(d.querySelector("#auth-action").closest(".settings-group").contains(d.querySelector("#disconnect")));
  }finally{f.close();}
});
test("an old server without email does not present an email-shaped display name as verified identity",async()=>{
  const f=await fixture({name:"arbitrary@example.test"});try{
    assert.equal(f.w.document.querySelector("#identity").textContent,"Connected");
  }finally{f.close();}
});
test("library and settings display a missing project name without treating it as unclassified or exposing its ID",async()=>{
  const f=await fixture();try{
    const d=f.w.document;
    assert.match(d.querySelector("#rows .project").textContent,/name unavailable/);
    for(const id of ["filter","target"]){
      const o=[...d.getElementById(id).options].find(x=>x.value===pid);
      assert.ok(o);assert.match(o.textContent,/Unnamed project/);assert.ok(!o.textContent.includes(pid));
    }
    d.querySelector("#settings-label").onclick();await settle(()=>!d.querySelector("#ai-options").hidden);
    assert.equal(d.querySelector("#ai-options").tagName,"DETAILS");assert.equal(d.querySelector("#ai-options").open,false);
    assert.equal(d.querySelector("#ai-heading").tagName,"SUMMARY");
    assert.ok(!d.querySelector("#settings").textContent.includes(pid));
  }finally{f.close();}
});
test("the explicit project filter removes repeated row metadata but retains unavailable-project warnings",async()=>{
  const f=await fixture();try{
    const d=f.w.document,filter=d.querySelector("#filter");filter.value=pid;filter.onchange();
    await settle(()=>d.querySelector("#rows li")&&!d.querySelector("#rows .project"));
    assert.ok(f.requests.some(p=>p.includes("project_id="+pid)));
    f.items[0].project_unavailable=true;filter.onchange();
    await settle(()=>d.querySelector("#rows .project")?.textContent==="Project unavailable");
    filter.value="";filter.onchange();
    await settle(()=>d.querySelector("#rows .project")?.textContent==="Project unavailable");
  }finally{f.close();}
});
test("failed and cancelled imports go to history without a permanent diagnostic card, and history is observation-only",async()=>{
  const f=await fixture();try{
    const {w,saved}=f,d=w.document,calls=[];
    saved.jobs=[{key:"synthetic",device:"device",phase:"attention",active:false,
      diagnostic:{category:"server",stage:"commit",code:"TASK_FAILED",recovery:"system_support",message:"PRIVATE_ERROR"}}];
    w.chrome.runtime.sendMessage=async m=>{calls.push(m);return {ok:true};};
    await d.querySelector("#history-link").onclick();
    assert.equal(d.querySelector("#jobs").children.length,0);
    assert.match(d.querySelector("#past").textContent,/Last import did not finish.*Choose source again/);
    assert.doesNotMatch(d.body.textContent,/Copy diagnostics|processing diagnostics|TASK_FAILED|PRIVATE_ERROR|system_support/);
    assert.deepEqual(calls.map(m=>m.kind),["observe-tasks"]);
    saved.jobs[0].phase="cancelled";await w.eval("renderJobs(true)");
    assert.match(d.querySelector("#past").textContent,/Last import cancelled/);assert.equal(d.querySelector("#jobs").children.length,0);
    assert.doesNotMatch(w.eval('problem(Error("PRIVATE_CONNECTION_STRING"))'),/PRIVATE/);
  }finally{f.close();}
});

test("the library task icon opens immediately and a delayed read cannot reopen the dismissed dialog",async()=>{
  const f=await fixture();try{
    const {w,saved}=f,d=w.document,b=d.querySelector("#history-link"),history=d.querySelector("#history");
    assert(b.closest("main"));assert(!b.closest("#settings"));assert(b.querySelector("svg path").getAttribute("d"));
    assert.equal(b.getAttribute("aria-label"),"Recent tasks");assert.equal(b.getAttribute("aria-controls"),history.id);
    const store=w.chrome.storage.local,get=store.get.bind(store),calls=[];
    w.chrome.runtime.sendMessage=async m=>{calls.push(m);return {ok:true};};
    let release;
    store.get=keys=>new Promise(resolve=>{release=()=>resolve(get(keys));});
    const opening=b.onclick();assert(history.open);assert(!d.querySelector("#settings").open);
    assert(d.querySelector("#history-list").hidden);assert.match(d.querySelector("#history-status").textContent,/Loading/);
    history.querySelector(".dismiss").click();assert(!history.open);
    release();await opening;assert(!history.open);assert.deepEqual(calls,[]);
    store.get=get;
    saved.jobs=[];await b.onclick();assert(history.open);assert.equal(d.querySelector("#past").textContent,"No tasks yet.");
    assert.deepEqual(calls.map(m=>m.kind),["observe-tasks"]);
    w.dispatchEvent(new w.CustomEvent("reader-surface-state",{detail:{active:false}}));
    assert(!history.open);
    saved.jobs=[{key:"resumed",device:"device",phase:"reading",active:true}];
    w.dispatchEvent(new w.CustomEvent("reader-surface-state",{detail:{active:true}}));
    await settle(()=>d.querySelector("#jobs details")?.dataset.key==="resumed");assert(!history.open);
  }finally{f.close();}
});

test("a failed task read does not expose stale controls and reopening reads the current ledger",async()=>{
  const f=await fixture();try{
    const {w,saved}=f,d=w.document,open=()=>d.querySelector("#history-link").onclick();
    const list=d.querySelector("#history-list"),status=d.querySelector("#history-status"),close=d.querySelector("#history .dismiss");
    saved.jobs=[{key:"first",device:"device",phase:"done",changedAt:Date.now(),cid:pid}];
    await open();assert(!list.hidden);assert(list.querySelector(".job-dismiss"));close.click();
    const store=w.chrome.storage.local,get=store.get;
    store.get=async()=>{throw Error("synthetic storage failure");};
    await open();assert(list.hidden);assert(!status.hidden);assert.match(status.textContent,/reopen to retry/);
    close.click();assert(!d.querySelector("#history").open);
    store.get=get;saved.jobs=[];await open();
    assert(!list.hidden);assert(status.hidden);assert(!list.querySelector(".job-dismiss"));
    assert.equal(d.querySelector("#past").textContent,"No tasks yet.");
  }finally{f.close();}
});

test("a focused or expanded notice survives expiry and retires when the reader leaves it",async()=>{
  const f=await fixture();try{
    const {w,saved}=f,d=w.document,now=Date.now();
    saved.jobs=[{key:"done",device:"device",changedAt:now,phase:"done",cid:pid,result:{action:"created",completeness:"complete"}}];
    await w.renderJobs();
    const summary=d.querySelector("#jobs summary");summary.focus();
    w.Date.now=()=>now+61000;await w.renderJobs();
    assert.equal(d.activeElement,summary);assert(summary.isConnected);
    summary.parentNode.open=true;summary.blur();await w.renderJobs();assert(summary.isConnected);
    summary.focus();summary.parentNode.open=false;await w.renderJobs();assert(summary.isConnected);
    summary.blur();await settle(()=>!summary.isConnected);
    await d.querySelector("#history-link").onclick();assert(d.querySelector("#past .job"));
  }finally{f.close();}
});

test("the library prioritizes a pending decision, then live progress, then recent partial and completed outcomes",async()=>{
  const f=await fixture();try{
    const {w,saved}=f,d=w.document,now=Date.now(),top=()=>d.querySelector("#jobs details")?.dataset.key;
    const pending={key:"choose",device:"device",mode:"append",iid:pid,phase:"append-ready",changedAt:now-4000};
    const active={key:"active",device:"device",phase:"processing",active:true,stats:{serverProgress:37},changedAt:now-1000};
    const partial={key:"partial",device:"device",phase:"done",cid:pid,losses:{files:2},title:"Review notes",changedAt:now-3000};
    const done={key:"done",device:"device",phase:"done",cid:pid,title:"Other notes",result:{action:"created",completeness:"complete"},changedAt:now};
    saved.jobs=[pending,active,partial,done,{...pending,key:"unrelated",device:"elsewhere",title:"PRIVATE"},{...active,key:"old",replacedBy:"active"}];
    f.changed({jobs:{newValue:saved.jobs}},"local");await settle(()=>top()==="choose");
    assert.equal(d.querySelectorAll("#jobs details").length,1);
    assert.equal(d.querySelector("#task-count").textContent,"2");
    assert.match(d.querySelector("#history-link").getAttribute("aria-label"),/2 need attention.*1 in progress/);
    assert.match(d.querySelector("#jobs").textContent,/choose a destination.*Review in Reader/);
    assert(!d.querySelector("#jobs .job-dismiss"));
    pending.phase="cancelled";await w.renderJobs(true);assert.equal(top(),"active");
    assert.match(d.querySelector("#jobs").textContent,/37%/);assert.doesNotMatch(d.body.textContent,/PRIVATE/);
    active.stats.serverProgress=51;await w.renderJobs();assert.match(d.querySelector("#jobs").textContent,/51%/);
    saved.jobs=[partial,done];await w.renderJobs();assert.equal(top(),"partial");
    assert.match(d.querySelector("#jobs").textContent,/Partially saved.*Review notes.*2 file warnings/);
    await d.querySelector("#jobs .job-dismiss").onclick();await w.renderJobs(true);
    assert.equal(top(),"done");assert(d.querySelector("#task-count").hidden);
    assert.equal(d.querySelectorAll("#past details").length,2);
    assert.match(d.querySelector("#jobs").textContent,/Conversation saved.*Other notes/);
    done.changedAt=now-65000;await w.renderJobs();assert.equal(top(),undefined);
    partial.changedAt=now;await w.renderJobs();assert.equal(top(),"partial","a new outcome is not suppressed");
    partial.changedAt=now-86401000;await w.renderJobs(true);assert.equal(top(),undefined);assert.equal(d.querySelectorAll("#past details").length,2);
  }finally{f.close();}
});

test("the activity row covers capture, upload, scheduled checks, interruptions, append failures and export states",async()=>{
  const f=await fixture();try{
    const {w,saved}=f,d=w.document,now=Date.now(),job={key:"task",device:"device",changedAt:now};
    for(const [phase,extra,copy] of [
      ["source-starting",{},/Preparing to read/],["reading",{active:true},/Reading conversation/],
      ["upload-wait",{active:true},/Queued for upload/],["uploading",{active:true,step:{stage:"upload",done:25,total:90}},/25 B \/ 90 B/],
      ["check",{nextCheckAt:now+10000},/Receipt check scheduled/],
      ["capture-interrupted",{},/Capture interrupted.*Choose source again/],["append-attention",{mode:"append",iid:pid},/Append needs attention.*Review in Reader/],
      ["upload-paused",{packageReady:true},/Resume upload.*Cancel unreceived upload/]
    ]){
      saved.jobs=[{...job,phase,...extra}];await w.renderJobs(true);
      assert.match(d.querySelector("#jobs").textContent,copy);
      if(extra.packageReady||extra.active||extra.nextCheckAt)assert(!d.querySelector(".job-dismiss"));
    }
    saved.jobs=[];saved.exportJob={...job,key:"export-key",id:"export-request"};await w.renderJobs(true);
    assert.match(d.querySelector("#jobs").textContent,/Preparing context package/);assert(!d.querySelector(".job-dismiss"));
    saved.exportJob.aid="file";await w.renderJobs(true);assert.match(d.querySelector("#jobs").textContent,/Download context package/);
    await d.querySelector("#jobs .job-dismiss").onclick();await w.renderJobs(true);
    assert.equal(saved.exportJob.aid,"file");assert.equal(d.querySelector("#jobs").childElementCount,0);
    assert.match(d.querySelector("#past").textContent,/Download context package/);
    saved.exportJob={...job,key:"another-export",aid:"another-file",delivery:{partial:true,files:2}};
    await w.renderJobs(true);
    assert.match(d.querySelector("#jobs summary").textContent,/some files missing/);
    assert.equal(d.querySelector("#jobs .job").dataset.tone,"warning");
    assert.equal(d.querySelector("#task-count").textContent,"1");
  }finally{f.close();}
});

test("a settled receipt can be hidden and restored without mutating jobs or suppressing later required action",async()=>{
  const f=await fixture();try{
    const {w,saved}=f,d=w.document,j={device:"device",key:"a",changedAt:Date.now(),phase:"done",cid:pid,title:"Synthetic"};
    saved.jobs=[j];const initial=JSON.stringify(saved.jobs);
    await d.querySelector("#history-link").onclick();
    const hide=d.querySelector("#past .job-dismiss");assert.match(hide.getAttribute("aria-label"),/Hide from recent tasks.*Synthetic/);
    await hide.onclick();await w.renderJobs(true);assert.equal(JSON.stringify(saved.jobs),initial);
    assert.equal(d.querySelector("#past").children.length,0);assert(!d.querySelector("#hidden-tasks").hidden);
    assert.equal(d.querySelector("#jobs").children.length,0);assert.equal(d.querySelectorAll("#folded details").length,1);
    await d.querySelector("#folded .job-dismiss").onclick();await w.renderJobs(true);
    assert(d.querySelector("#hidden-tasks").hidden);assert.equal(d.querySelectorAll("#past details").length,1);
    await d.querySelector("#past .job-dismiss").onclick();saved.jobs=[{...j,phase:"reconnect"}];
    await w.renderJobs(true);assert(d.querySelector("#hidden-tasks").hidden);
    assert.match(d.querySelector("#jobs").textContent,/Reconnect/);assert(!d.querySelector(".job-dismiss"));
    await d.querySelector("#past button").onclick();assert(!d.querySelector("#history").open);assert(d.querySelector("#settings").open);
    await settle(()=>!d.querySelector("#ai-options").hidden);
  }finally{f.close();}
});

test("legacy notice stamps, stale actions and device changes cannot suppress another task or expose old history",async()=>{
  const f=await fixture();try{
    const {w,saved}=f,d=w.document,now=Date.now(),j={device:"device",key:"a",changedAt:now,phase:"capture-interrupted",title:"Private notes"};
    saved.jobs=[j];saved.seenWarnings=["a:"+now];await w.renderJobs(true);
    assert(!d.querySelector("#jobs details"));const stale=d.querySelector("#past .job-dismiss");
    saved.jobs=[{...j,changedAt:now+1,phase:"review",review:{action:"new",receipt:"a".repeat(64)}}];
    await stale.onclick();assert.equal(saved.hiddenTasks,undefined);
    await d.querySelector("#history-link").onclick();assert(d.querySelector("#jobs details"));
    saved.device=null;f.changed({device:{newValue:null}},"local");
    assert(!d.querySelector("#history").open);assert(d.querySelector("#library-bar").hidden);
    for(const id of ["jobs","past","folded","task-count","task-status"])assert.equal(d.getElementById(id).textContent,"");
    await settle(()=>!d.querySelector("#pair").hidden);
  }finally{f.close();}
});

test('only the newest actionable state appears; polling does not reorder history and resolution removes its notice',async()=>{
 const f=await fixture();try{const {w,saved}=f,d=w.document;const a={key:'a',device:'device',phase:'reconnect',active:false,changedAt:90},b={key:'b',device:'device',phase:'reconnect',active:false,changedAt:40};saved.jobs=[a,b];
 await w.eval('renderJobs(true)');assert.equal(d.querySelector('#jobs details').dataset.key,'a');assert.deepEqual([...d.querySelectorAll('#past details')].map(x=>x.dataset.key),['a','b']);
 assert.equal(w.ReaderProgress.stateTime(a,{percent:99,nextCheckAt:12345},200),90);assert.equal(w.ReaderProgress.stateTime(a,{phase:'done'},200),200);
 a.phase='done';a.changedAt=200;await w.eval('renderJobs(true)');assert.equal(d.querySelector('#jobs details').dataset.key,'b');b.phase='cancelled';await w.eval('renderJobs(true)');assert.equal(d.querySelector('#jobs').children.length,0);
 }finally{f.close();}});

test("an unrelated task update preserves the review target, keyboard focus and expanded history",async()=>{
  const f=await fixture();try{
    const {w,saved}=f,d=w.document,target="00000000-0000-4000-8000-000000000021";
    saved.jobs=[{key:"review",device:"device",phase:"review",active:false,mode:"save",changedAt:20,
      review:{receipt:"a".repeat(64),action:"conflict",reason:"other_source_record",partial:false,live_share:false,
        targets:[{id:target,title:"Synthetic retained copy",proof:"b".repeat(64)}]}},
      {key:"upload",device:"device",phase:"uploading",active:true,changedAt:10,stats:{bytesSent:10}}];
    await w.eval("renderJobs(true)");d.querySelector("#history").showModal();
    const box=d.querySelector('#past [data-key="review"]');box.open=true;
    const select=box.querySelector("select");select.value=target;select.dispatchEvent(new w.Event("change"));select.focus();
    saved.jobs[1].stats.bytesSent=20;await w.eval("renderJobs(true)");
    assert.equal(d.querySelector('#past [data-key="review"]'),box,"unchanged tasks retain their actual nodes");
    assert.equal(select.value,target);assert.equal(d.activeElement,select);assert(box.open);
    saved.jobs[0].review.receipt="c".repeat(64);await w.eval("renderJobs(true)");
    const replaced=d.querySelector('#past [data-key="review"] select');
    assert.notEqual(replaced,select);assert.equal(replaced.value,"","changed receipt requires a fresh decision");
  }finally{f.close();}
});

test("a late prior-account initialization cannot replace the new account's capabilities or destination",async()=>{
  const f=await fixture();let release;try{
    const {w,saved}=f,d=w.document,late=new Promise(r=>release=r),nextProject="00000000-0000-4000-8000-000000000031";
    let started=false;
    w.ReaderClient.request=async(id,p)=>{
      if(id==="device"&&p==="capabilities"){started=true;return {json:()=>late};}
      return {json:async()=>p==="capabilities"?{capture:true,catalog_names:true,catalog_details:true}:
        p==="projects"?[{id:nextProject,name:"New account project"}]:{items:[],has_more:false}};
    };
    const oldInit=w.eval("init()");await settle(()=>started);
    const prior=saved.device;saved.device={...prior,id:"next-device",user:"next-owner",email:"new@example.test"};
    saved.destination={device:"next-device",project:nextProject};
    f.changed({device:{oldValue:prior,newValue:saved.device}},"local");
    await settle(()=>[...d.querySelector("#view").options].some(o=>o.value==="pinned"));
    release({capture:false,catalog_names:true,catalog_details:false});await oldInit;
    assert.equal(d.querySelector("#identity").textContent,"new@example.test");
    assert.equal(d.querySelector("#choose").disabled,false);
    assert([...d.querySelector("#view").options].some(o=>o.value==="pinned"));
    assert.equal(d.querySelector("#target").value,nextProject);
  }finally{release?.({});f.close();}
});

test("background export failure uses a friendly error and retains the original request",async()=>{
  const f=await fixture();try{
    const {w,saved}=f,d=w.document;saved.exportJob={device:"device",id:"synthetic-export",key:"synthetic-request"};
    w.ReaderClient.request=async()=>{throw Error("PRIVATE_NETWORK_DETAILS");};
    await w.eval("pollExport()");
    assert.doesNotMatch(d.querySelector("#error").textContent,/PRIVATE_NETWORK_DETAILS/);
    assert.match(d.querySelector("#error").textContent,/not completed/i);
    assert.equal(saved.exportJob.key,"synthetic-request");
  }finally{f.close();}
});

test("same receipt bookkeeping preserves a selected target but a changed target proof clears it",async()=>{
  const f=await fixture();try{
    const {w,saved}=f,d=w.document,target="00000000-0000-4000-8000-000000000021";
    const job={key:"review",device:"device",mode:"save",phase:"review",active:false,
      review:{receipt:"a".repeat(64),action:"conflict",targets:[{id:target,title:"Synthetic",proof:"b".repeat(64)}]}};
    saved.jobs=[job];await w.eval("renderJobs(true)");const select=d.querySelector("#past select");
    select.value=target;select.dispatchEvent(new w.Event("change"));
    job.observedAt=100;await w.eval("renderJobs(true)");
    assert.equal(d.querySelector("#past select").value,target);
    job.review.targets[0].proof="c".repeat(64);await w.eval("renderJobs(true)");
    assert.equal(d.querySelector("#past select").value,"");
  }finally{f.close();}
});
