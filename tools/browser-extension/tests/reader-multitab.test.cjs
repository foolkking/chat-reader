// Real service worker admission, one-use tickets and source actions. The browser
// tab registry and the Reader API below contain only synthetic identities.
const test=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),vm=require("node:vm"),{webcrypto:crypto}=require("node:crypto");
const extension="a".repeat(32),origin="https://reader.example.test";
const event={addListener(){}};
function area(state){return {
  async get(keys){return structuredClone(keys===null?state:Object.fromEntries([].concat(keys).map(key=>[key,state[key]])));},
  async set(value){Object.assign(state,structuredClone(value));},async remove(key){delete state[key];}
};}
function fixture(){
  const device={id:"device",user:"owner",origin},local={device,destination:{device:device.id,project:null},jobs:[]};
  const listeners=[],locks=new Map(),tabs=new Map(),session={},opened=[];let onCapabilities;
  for(const id of [1,2])tabs.set(id,{id,url:"https://chatgpt.com/c/source-"+id,doc:"doc-"+id});
  function activate(id){for(const tab of tabs.values())tab.active=tab.id===id;}
  activate(1);
  const env=vm.createContext({URL,TextEncoder,crypto,READER_ORIGIN:origin,importScripts(){},
    navigator:{locks:{request(name,fn){
      const work=(locks.get(name)||Promise.resolve()).then(fn);locks.set(name,work.catch(()=>{}));return work;
    }}},
    ReaderClient:{trust:Promise.resolve(),boundDevice:async()=>local.device,rememberSources:async()=>{},rememberedSource:async()=>false,
      async request(_device,p){if(p.startsWith("imports/"))return Response.json({mode:"selective_append",status:"previewed"});
        assert.equal(p,"capabilities");await onCapabilities?.();
        return Response.json({protocol:1,import_profile:"reader-chat-v1",capture:true,resumable_capture:true,selective_append:true});}},
    chrome:{runtime:{id:extension,getURL:p=>"chrome-extension://"+extension+"/"+p,getContexts:async()=>[{}],
      onMessage:{addListener:f=>listeners.push(f)},onConnect:event,onInstalled:event,onStartup:event},
      storage:{local:area(local),session:area(session),onChanged:event},alarms:{onAlarm:event},downloads:{onChanged:event},
      tabs:{create:async t=>opened.push(t),get:async id=>structuredClone(tabs.get(id)),sendMessage:async(id,m,{documentId})=>{
        const t=tabs.get(id);return {current:t?.doc===documentId&&new URL(t.url).pathname===m.path&&
          (t.active||m.requireForeground===false)};
      }}}
  });
  env.ReaderStore=env.chrome.storage;
  for(const file of ["progress","source-actions","batch-model","background"])
    vm.runInContext(fs.readFileSync(path.join(__dirname,"../reader/"+file+".js"),"utf8"),env,{filename:file});
  function send(m,s){return new Promise(resolve=>{for(const listener of listeners)if(listener(m,s,resolve))return;resolve(null);});}
  function action(tab,kind="start",fields={}){
    const t=tabs.get(tab);return send({kind,path:new URL(t.url).pathname,...fields},{id:extension,tab:{id:tab,active:t.active},
      documentId:t.doc,url:t.url,frameId:0,documentLifecycle:"active"});
  }
  const host=m=>send({kind:"host-rpc",origin,...m},{url:"chrome-extension://"+extension+"/host.html"});
  const claim=(ticket,tab,doc="doc-"+tab)=>host({op:"ticket",ticket,tab,doc});
  return {local,tabs,session,opened,activate,action,claim,host,onCapabilities:fn=>{onCapabilities=fn;}};
}
test("foreign offscreen origin cannot read or change this instance's ledger; a foreign ticket cannot start a job",async()=>{
  const f=fixture(),foreign="https://other.example.test";
  for(const op of ["jobs","saveJobs","device","access"])assert.ok((await f.host({op,origin:foreign,device:"device",jobs:[{}]})).error);
  const started=await f.action(1);f.session["ticket:"+started.ticket].origin=foreign;
  assert.ok((await f.claim(started.ticket,1)).error);assert.equal(f.local.jobs.length,0);
});
test("a slow foreground save continues after switching tabs and does not serialize another conversation's admission",async()=>{
  const f=fixture(),entered=Promise.withResolvers(),release=Promise.withResolvers();let n=0;
  f.onCapabilities(async()=>{if(++n===1){entered.resolve();await release.promise;}});
  const a=f.action(1);await entered.promise;f.activate(2);
  const b=f.action(2);let timer;
  try{
    const second=await Promise.race([b,new Promise(r=>{timer=setTimeout(()=>r(null),1500);})]);
    assert.ok(second?.ticket,"B must obtain its own ticket while A's Reader request is held");
    assert.equal((await f.claim(second.ticket,2)).value.attempt,second.attempt);
    release.resolve();const first=await a;assert.ok(first.ticket,"A's hidden document is still the clicked source");
    assert.equal((await f.claim(first.ticket,1)).value.attempt,first.attempt);
    assert.notEqual(first.attempt,second.attempt);assert.equal(new Set(f.local.jobs.map(j=>j.sourceKey)).size,2);
    assert.equal((await f.action(2)).state,"saving");assert.equal(f.local.jobs.length,2);
  }finally{clearTimeout(timer);release.resolve();await Promise.all([a,b]);}
});
test("switching tabs preserves a granted ticket; a different tab cannot consume or invalidate it",async()=>{
  const f=fixture(),a=await f.action(1,"start-append");f.activate(2);
  assert.ok((await f.claim(a.ticket,2)).error);
  const actual=await f.claim(a.ticket,1);
  assert.equal(actual.value?.attempt,a.attempt);assert.ok((await f.claim(a.ticket,1)).error);
  const bound={op:"source-current",tab:1,doc:"doc-1",path:"/c/source-1"};
  assert.equal((await f.host(bound)).value,true);f.tabs.get(1).doc="replacement";
  assert.equal((await f.host(bound)).value,false);
});
test("new hidden actions, replaced documents, changed routes, closed tabs and account changes are refused",async()=>{
  for(const change of ["document","route","close","owner"]){
    const f=fixture(),a=await f.action(1);assert.ok(a.ticket);f.activate(2);
    assert.equal((await f.action(1)).error,"changed");
    if(change==="document")f.tabs.get(1).doc="replacement";
    if(change==="route")f.tabs.get(1).url="https://chatgpt.com/c/source-2";
    if(change==="close")f.tabs.delete(1);
    if(change==="owner")f.local.device={...f.local.device,user:"different-owner"};
    assert.ok((await f.claim(a.ticket,1)).error);assert.equal(f.local.jobs.length,0);
  }
});
test("two documents for the same source still receive just one ticket",async()=>{
  const f=fixture();f.tabs.get(2).url=f.tabs.get(1).url;f.tabs.get(2).active=true;
  const result=await Promise.all([f.action(1),f.action(2)]);
  assert.equal(result.filter(r=>r.ticket).length,1);assert.equal(result.filter(r=>r.state==="saving").length,1);
});
test("background append completion does not steal focus or claim a different source's task",async()=>{
  const f=fixture(),a=await f.action(1,"start-append");await f.claim(a.ticket,1);
  f.local.jobs[0].iid=crypto.randomUUID();f.local.jobs[0].phase="append-ready";f.activate(2);
  const fields={attempt:a.attempt,afterCapture:true};
  assert.equal((await f.action(1,"open-append",fields)).deferred,true);assert.equal(f.opened.length,0);
  assert.equal((await f.action(2,"open-append",fields)).error,"changed");assert.equal(f.opened.length,0);
  f.activate(1);assert.equal((await f.action(1,"open-append",{attempt:a.attempt})).ok,true);assert.equal(f.opened.length,1);
});
