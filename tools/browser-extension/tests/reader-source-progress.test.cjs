// Isolated control + real progress components; no browser account/network.
const test=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {JSDOM}=require("jsdom");
async function fixture(initial,{capture}={}){
  const dom=new JSDOM("<body></body>",{url:"https://chatgpt.com/c/synthetic-progress",runScripts:"outside-only",pretendToBeVisual:true});
  const w=dom.window,watchers=[],observers=[],requests=[],listeners=[];let backend=initial,root;
  const Observer=w.MutationObserver;
  w.MutationObserver=class extends Observer{constructor(fn){super(fn);observers.push(this);}};
  const attach=w.Element.prototype.attachShadow;
  w.Element.prototype.attachShadow=function(options){root=attach.call(this,options);return root;};
  Object.defineProperty(w.navigator,"language",{value:"zh-CN"});
  Object.defineProperty(w.navigator,"clipboard",{value:{async writeText(){assert.fail("No diagnostics may be copied");}}});
  w.Date.now=()=>4000;
  w.ReaderPageIndex={sample:()=>1,observeLayout(fn){fn({bottom:76,edge:720,top:0});}};
  w.chrome={runtime:{id:"synthetic",getManifest:()=>({version:"synthetic"}),onMessage:{addListener:f=>listeners.push(f)},
    async sendMessage(message){requests.push(message);return backend;},
    connect(){return {onMessage:{addListener(fn){watchers.push(fn);}},onDisconnect:{addListener(){}},disconnect(){}};}}};
  for(const f of ["glyphs.js","progress.js","source-control.js"])w.eval(fs.readFileSync(path.join(__dirname,"../reader",f),"utf8"));
  w.ReaderSourceControl({pathId:()=>"synthetic-progress",capture:capture||(()=>{throw Error("Capture is outside this presentation test.");}),cancel(){}});
  const settle=()=>new Promise(resolve=>setImmediate(resolve));await settle();
  return {root,w,requests,listeners,close:()=>{observers.forEach(o=>o.disconnect());w.close();},setBackend:value=>{backend=value;},
    async settle(){for(let i=0;i<4;i++)await settle();},
    async update(value){backend=value;await Promise.all(watchers.map(fn=>fn({refresh:true})));await settle();}};
}
test("mount and initial pageshow check once, real returns refresh without duplicating an in-flight lookup",async()=>{
  const f=await fixture({state:"previous"});
  const checks=()=>f.requests.filter(r=>r.kind==="source-state"&&r.revisit);
  try{
    assert.equal(checks().length,1);
    f.w.dispatchEvent(new f.w.PageTransitionEvent("pageshow",{persisted:false}));
    await f.settle();
    assert.equal(checks().length,1);
    f.w.dispatchEvent(new f.w.PageTransitionEvent("pageshow",{persisted:true}));
    f.w.document.dispatchEvent(new f.w.Event("visibilitychange"));
    f.w.dispatchEvent(new f.w.Event("focus"));
    await f.settle();
    assert.equal(checks().length,2);
    f.w.dispatchEvent(new f.w.Event("focus"));
    await f.settle();
    assert.equal(checks().length,3);
    await f.update({state:"connect"});
    assert.match(f.root.querySelector(".main").textContent,/连接/);
  }finally{f.close();}
});
test("a queued live save shows waiting rather than fake upload progress or a capture-cancel action",async()=>{
  let publish,finish;
  const f=await fixture({state:"save"},{capture:async(_start,_excerpt,_batch,onProgress)=>{
    publish=onProgress;await new Promise(r=>{finish=r;});
  }});
  try{
    f.root.querySelector(".main").onclick({isTrusted:true});await f.settle();
    publish({stage:"package",done:200,total:200,packageBytes:200});
    publish({stage:"upload-wait",packageBytes:200});
    assert.match(f.root.querySelector(".main").textContent,/等待上传/);
    assert.equal(f.root.querySelector("progress").hidden,true);
    assert.equal(f.root.querySelector(".toggle").disabled,true);
    publish({stage:"upload",done:20,total:200});
    assert.match(f.root.querySelector(".main").textContent,/正在保存/);
    assert.equal(f.root.querySelector("progress").value,20);
    f.setBackend({state:"saving",taskPhase:"received"});finish();await f.settle();
    assert.match(f.root.querySelector(".read-progress>p").textContent,/Reader 已接收/);
  }finally{finish?.();f.close();}
});
test("content attests the exact hidden document only when the worker explicitly waives foreground",async()=>{
  const f=await fixture({state:"save"});try{
    Object.defineProperty(f.w.document,"visibilityState",{value:"hidden",configurable:true});
    const ask=fields=>{let response;for(const listener of f.listeners)listener({kind:"reader-confirm-path",
      path:"/c/synthetic-progress",...fields},{id:"synthetic"},r=>{response=r;});return response;};
    assert.equal(ask({}).current,false);assert.equal(ask({requireForeground:false}).current,true);
    assert.equal(ask({requireForeground:false,path:"/c/not-this-document"}).current,false);
  }finally{f.close();}
});
test("a stopped full save exposes a fresh import and uses no diagnostic controls",async()=>{
  let calls=0;
  const f=await fixture({state:"restart",progressKey:"synthetic",taskPhase:"attention",stats:{},
    diagnostic:{category:"server",stage:"commit",code:"TASK_FAILED",recovery:"system_support"}},
    {capture:async()=>{calls++;}});
  try{
    assert.match(f.root.querySelector(".main").textContent,/重新导入/);
    assert.equal(f.root.querySelector(".diagnostic, .read-progress details"),null);
    f.root.querySelector(".main").onclick({isTrusted:true});await f.settle();assert.equal(calls,1);
  }finally{f.close();}
});
test("card work uses the existing compact progress slot and clears only on the actual saved state",async()=>{
 const f=await fixture({state:"saving",taskPhase:"reading",step:{stage:"card-text"},stats:{sourceBytes:100}});
 try{
   assert.match(f.root.querySelector(".read-progress>p").textContent,/恢复卡片文字/);
   await f.update({state:"saving",taskPhase:"reading",step:{stage:"card-render",done:1,total:3},stats:{sourceBytes:100}});
   assert.match(f.root.querySelector(".read-progress>p").textContent,/渲染本条回答的卡片.*1 \/ 3/);
   assert.equal(f.root.querySelectorAll(".read-progress").length,1);
   assert.equal(f.root.querySelector(".diagnostic,details"),null);
   await f.update({state:"saving",taskPhase:"received",step:{stage:"upload",done:100,total:100}});
   assert.match(f.root.querySelector(".read-progress>p").textContent,/Reader 已接收/);
   assert.equal(f.root.querySelector(".read-progress").hidden,false);
   await f.update({state:"saving",taskPhase:"processing",serverUnits:{stage:"saving_attachments",done:12345,total:15000}});
   assert.equal(f.root.querySelector(".read-progress>p").textContent,"保存附件 · 12345/15000");
   await f.update({state:"saving",taskPhase:"processing",serverUnits:{stage:"search",done:41000}});
   assert.equal(f.root.querySelector(".read-progress>p").textContent,"构建搜索索引 · 已索引 41000 项");
   await f.update({state:"saving",taskPhase:"processing",serverUnits:null,stats:{serverProgress:98}});
   assert.equal(f.root.querySelector(".read-progress>p").textContent,"Reader 正在处理 · 98%");
   await f.update({state:"saved",taskPhase:"done"});
   assert.equal(f.root.querySelector(".read-progress").hidden,true);
 }finally{f.close();}
});
test("resuming clears the stopped UI, retains measured bytes and does not show technical details or a meter on completion",async()=>{
  const f=await fixture({state:"paused",stats:{sourceBytes:100,uploadBytes:10},step:{stage:"upload",done:10,total:20},
    startedAt:1000,finishedAt:1500,diagnostic:{category:"network",stage:"upload",code:"NETWORK_UNAVAILABLE"}});
  try{
    assert.equal(f.root.querySelector(".read-progress").hidden,true);
    assert.equal(f.root.querySelector(".progress-elapsed,.diagnostic,details"),null);
    await f.update({state:"saving",stats:{uploadBytes:20},step:{stage:"upload",done:20,total:20},
      startedAt:1000,finishedAt:null,diagnostic:null});
    assert.match(f.root.querySelector(".read-progress>p").textContent,/20 B \/ 20 B.*100 B/);
    assert.doesNotMatch(f.root.textContent,/NETWORK_UNAVAILABLE|复制诊断/);
    await f.update({state:"saved",finishedAt:3000,diagnostic:null,stats:{uploadBytes:20}});
    assert.equal(f.root.querySelector(".read-progress").hidden,true,"durable measurements no longer occupy the completed UI");
    assert.equal(f.root.querySelector(".read-progress>progress").hidden,true,"completion must not leave an upload activity meter");
  }finally{f.close();}
});
test("an existing full-source conversation has an incremental-update main action and a separate open-saved action",async()=>{
  let captures=0;
  const f=await fixture({state:"previous"},{
    async capture(_start,excerpt){assert.equal(excerpt,false);captures++;}
  });
  try{
    assert.match(f.root.querySelector(".main").textContent,/检查并更新/);
    f.root.querySelector(".main").onclick({isTrusted:false});await f.settle();assert.equal(captures,0);
    f.root.querySelector(".main").onclick({isTrusted:true});await f.settle();assert.equal(captures,1);
    f.root.querySelector(".toggle").onclick({isTrusted:true});
    const open=[...f.root.querySelectorAll(".menu button")].find(b=>b.textContent==="打开已存版本");
    assert.ok(open);open.onclick({isTrusted:true});await f.settle();
    assert.equal(f.requests.at(-1).kind,"open-saved");assert.equal(captures,1);
  }finally{f.close();}
});
test("an append retains its own attempt, final state and counters rather than the previous full save",async()=>{
  let f;
  f=await fixture({state:"saved",progressKey:"save-record",stats:{sourceBytes:9000},startedAt:1000,finishedAt:2000},{
    async capture(onStart,excerpt,_batch,onProgress){
      assert.equal(excerpt,true);onStart("synthetic-append-attempt");
      onProgress({stage:"upload",done:20,total:20,sourceBytes:100,uploadBytes:20,packageBytes:20});
      f.setBackend({state:"append-ready",progressKey:"append-record",taskPhase:"append-ready",
        stats:{sourceBytes:100,uploadBytes:20,packageBytes:20},step:{stage:"upload",done:20,total:20},startedAt:4000,finishedAt:4000});
    }
  });
  try{
    f.root.querySelector(".toggle").onclick({isTrusted:true});
    const actions=[...f.root.querySelectorAll(".menu button")];
    assert.deepEqual(actions.map(b=>b.textContent).filter(t=>/选择消息|新建对话/.test(t)),["选择消息追加到…"]);
    actions.find(b=>b.textContent==="选择消息追加到…").onclick({isTrusted:true});
    await f.settle();
    assert.equal(f.requests.filter(r=>r.kind==="source-state").at(-1).attempt,"synthetic-append-attempt");
    assert.doesNotMatch(f.root.querySelector(".read-progress>p").textContent,/9000|8.8 KiB/);
    assert.match(f.root.querySelector(".main").textContent,/继续追加/);
    assert.equal(f.root.querySelector(".read-progress").hidden,true);
    assert.equal(f.root.querySelector(".read-progress>progress").hidden,true);
    f.root.querySelector(".main").onclick({isTrusted:true});await f.settle();
    assert.equal(f.requests.at(-1).kind,"open-append");assert.equal(f.requests.at(-1).attempt,"synthetic-append-attempt");
    await f.update({state:"append-complete",progressKey:"append-record",taskPhase:"append-complete",
      stats:{sourceBytes:100,uploadBytes:20},startedAt:4000,finishedAt:4000,diagnostic:null});
    assert.match(f.root.querySelector(".main").textContent,/追加已完成/);
    assert.equal(f.root.querySelector(".read-progress").hidden,true);
    await f.update({state:"append-complete",created:true,progressKey:"another-record",taskPhase:"append-complete"});
    assert.match(f.root.querySelector(".main").textContent,/已新建对话/);
    f.root.querySelector(".main").onclick({isTrusted:true});await f.settle();
    assert.equal(f.requests.at(-1).kind,"open-append");
    await f.update({state:"append-partial",created:true,progressKey:"another-record",taskPhase:"append-complete"});
    assert.match(f.root.querySelector(".main").textContent,/已新建对话，部分内容缺失/);
  }finally{f.close();}
});
test("verified current opens Reader; a new suffix even after a partial save starts a real update",async()=>{
  let captures=0;const f=await fixture({state:"current"},{capture:async()=>{captures++;}});
  try{
    assert.match(f.root.querySelector(".main").textContent,/前往 Reader/);
    f.root.querySelector(".main").onclick({isTrusted:true});await f.settle();assert.equal(captures,0);
    assert.equal(f.requests.at(-1).kind,"open-saved");
    await f.update({state:"update",taskPhase:"done"});assert.match(f.root.querySelector(".main").textContent,/追加更新/);
    assert.equal(f.root.querySelector(".read-progress").hidden,true);
    f.root.querySelector(".main").onclick({isTrusted:true});await f.settle();assert.equal(captures,1);
    await f.update({state:"changed-source"});assert.match(f.root.querySelector(".main").textContent,/核对更新/);
  }finally{f.close();}
});
test("different opaque display records and account removal cannot blend or retain another task's measurements",async()=>{
  const f=await fixture({state:"paused",progressKey:"first",stats:{sourceBytes:9000,textBytes:8000},startedAt:1000,finishedAt:2000,
    diagnostic:{category:"network",stage:"upload",code:"NETWORK_UNAVAILABLE"}});
  try{
    await f.update({state:"saving",progressKey:"second",stats:{sourceBytes:50},startedAt:3000,finishedAt:null,diagnostic:null});
    assert.equal(f.root.querySelector(".read-progress>p").textContent,"累计读取 50 B");
    await f.update({state:"connect",progressKey:null});
    assert.equal(f.root.querySelector(".read-progress").hidden,true);
    assert.equal(f.root.querySelector(".read-progress>p").textContent,"");
    assert.doesNotMatch(f.root.querySelector(".read-progress").textContent,/9000|8000|50 B|NETWORK_UNAVAILABLE/);
  }finally{f.close();}
});
