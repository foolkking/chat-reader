const test=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path"),crypto=require("node:crypto");
const {JSDOM}=require("jsdom");
const tick=()=>new Promise(r=>setTimeout(r,0));
async function fixture({allowed=false}={}){
  const dom=new JSDOM('<div id="root"></div>',{runScripts:"outside-only",url:"https://reader.example.test"}),w=dom.window;
  const device={id:"00000000-0000-4000-8000-000000000001",user:"one",origin:"https://reader.example.test"};
  const state={device,allowed,items:[{id:"00000000-0000-4000-8000-000000000002",name:"Synthetic",version:"a".repeat(64),archived:false}],calls:[],changes:[],authorizations:0};
  w.crypto.randomUUID=()=>crypto.randomUUID();
  w.ReaderClient={authorizeProjects:async()=>{state.authorizations++;state.allowed=true;},request:async(d,p,o={})=>{
    state.calls.push({d,p,o});if(state.hold)return state.hold;
    if(p==="project-management")return {json:async()=>({allowed:state.allowed,items:structuredClone(state.items)})};
    if(state.fail)throw state.fail;
    if(p.endsWith("/access")){state.allowed=false;return {};}
    assert(state.allowed);const body=JSON.parse(o.body);
    if(o.method==="POST")state.items.push({...body,version:"b".repeat(64),archived:false});
    else {const item=state.items.find(x=>p.endsWith(x.id));Object.assign(item,body);}
    return {json:async()=>({})};
  }};
  w.eval(fs.readFileSync(path.join(__dirname,"../reader/project-manager.js"),"utf8"));
  const root=w.document.getElementById("root"),manager=w.ReaderProjectManager({root,L:(c,e)=>e,current:async()=>state.currentHold||state.device,onChange:items=>state.changes.push(items),onReconnect:()=>{state.reconnected=true;}});
  await manager.open(device);
  const button=name=>[...root.querySelectorAll("button")].find(e=>e.textContent===name);
  return {w,state,root,manager,button,close:()=>w.close()};
}
test("manager is read only until explicit authorization, never submits an import",async()=>{
  const f=await fixture();try{
    assert(f.button("Authorize project management"));assert(!f.button("Rename"));assert(!f.button("Archive"));
    assert.equal(f.state.authorizations,0);await f.button("Authorize project management").onclick();
    assert.equal(f.state.authorizations,1);assert(f.button("New project"));assert(f.button("Rename"));
    assert(f.state.calls.every(c=>c.p==="project-management"));assert.equal(f.root.querySelector("a"),null);
  }finally{f.close();}
});
test("rename and archive are explicit, versioned and preserve conversation membership",async()=>{
  const f=await fixture({allowed:true});try{
    f.button("Rename").click();const input=f.root.querySelector("input[type=text]");input.value="  <测试> & Name  ";input.dispatchEvent(new f.w.Event("input"));
    f.root.querySelector("form").dispatchEvent(new f.w.Event("submit",{cancelable:true}));await tick();await tick();
    const mutation=f.state.calls.find(c=>c.o.method==="PATCH");assert.deepEqual(JSON.parse(mutation.o.body),{version:"a".repeat(64),name:"<测试> & Name"});
    assert.equal(f.root.querySelector("测试"),null);
    f.button("Archive").click();assert.match(f.root.textContent,/Conversations stay intact/);
    assert.equal(f.state.calls.filter(c=>c.o.method==="PATCH").length,1);
    f.button("Cancel").click();assert.equal(f.state.calls.filter(c=>c.o.method==="PATCH").length,1);
  }finally{f.close();}
});
test("uncertain creation retries same identity and refresh reconciles it",async()=>{
  const f=await fixture({allowed:true});try{
    f.button("New project").click();const input=f.root.querySelector("input[type=text]");input.value="New";input.dispatchEvent(new f.w.Event("input"));
    f.state.fail=new TypeError("network");f.root.querySelector("form").dispatchEvent(new f.w.Event("submit",{cancelable:true}));await tick();await tick();
    const first=JSON.parse(f.state.calls.find(c=>c.o.method==="POST").o.body);
    assert.match(f.root.textContent,/Result unconfirmed/);f.state.fail=null;
    f.state.items.push({...first,version:"b".repeat(64),archived:false});await f.button("Refresh").onclick();
    assert(!f.root.querySelector("form"));assert.equal(f.state.calls.filter(c=>c.o.method==="POST").length,1);
  }finally{f.close();}
});
test("revoked permissions cannot be retried as a privileged write",async()=>{
  const f=await fixture({allowed:true});try{
    f.button("Rename").click();f.state.fail=Object.assign(Error(),{status:403});
    f.root.querySelector("form").dispatchEvent(new f.w.Event("submit",{cancelable:true}));await tick();await tick();
    assert(f.button("Authorize project management"));assert(f.button("Save").disabled);
    f.state.fail=null;
    await f.button("Refresh").onclick(); // a live permission read is the only way to update this state
    await f.button("Turn off permission").onclick();assert.equal(f.state.allowed,false);
    assert(f.state.calls.every(c=>!c.p.startsWith("imports")));
  }finally{f.close();}
});
test("account changes and closed surfaces discard late reads and mutations",async()=>{
  const f=await fixture({allowed:true});try{
    let release;f.state.hold=new Promise(r=>release=r);const pending=f.button("Refresh").onclick();await tick();
    f.manager.close();f.state.device={...f.state.device,user:"other"};const before=f.state.changes.length;
    release({json:async()=>({allowed:true,items:[{id:"foreign",name:"Private"}]})});await pending;
    assert.equal(f.state.changes.length,before);assert(!f.root.textContent.includes("Private"));
  }finally{f.close();}
});
test("closing while identity validation awaits storage cannot publish late permission data",async()=>{
  const f=await fixture({allowed:true});try{
    let release;f.state.currentHold=new Promise(r=>release=r);
    const pending=f.button("Refresh").onclick();await tick();
    const before=f.state.calls.length,changes=f.state.changes.length;f.manager.close();release(f.state.device);await pending;
    assert.equal(f.state.calls.length,before);assert.equal(f.state.changes.length,changes);
  }finally{f.close();}
});
