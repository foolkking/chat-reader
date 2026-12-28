// Two extension documents, a restarted service worker and synthetic receipts. No browser/account access.
const test=require("node:test"),assert=require("node:assert/strict"),vm=require("node:vm"),fs=require("node:fs"),path=require("node:path");
const {webcrypto:crypto}=require("node:crypto");
const origin="https://reader.example.test",project=crypto.randomUUID(),iid=crypto.randomUUID(),key=crypto.randomUUID();
const intent={version:1,user:"test-user",scope:"a".repeat(64),branch:"b".repeat(64),project,textOnly:true,existing:null};
async function fixture(){
  const local={device:{id:"device",user:intent.user,origin},destination:{device:"device",project:null,textOnly:false},jobs:[]},session={};
  const phases=[],locks=new Map(),observed=[];let binding=null,projects=[{id:project}];
  const store=state=>({async get(keys){return structuredClone(keys===null?state:Object.fromEntries((Array.isArray(keys)?keys:[keys]).map(k=>[k,state[k]])));},
    async set(p){Object.assign(state,structuredClone(p));},async remove(key){delete state[key];}});
  function worker(){
    const env=vm.createContext({TextEncoder,crypto,READER_ORIGIN:origin,currentSource:async()=>true,source:()=>true,
      chrome:{runtime:{onConnect:{addListener(){}}},storage:{local:store(local),session:store(session)}},
      navigator:{locks:{request(name,f){const tail=(locks.get(name)||Promise.resolve()).then(f);locks.set(name,tail.catch(()=>{}));return tail;}}},
      observeReceipts:async(device,k)=>{observed.push(k);phases.shift()?.(local.jobs.find(j=>j.key===k));},
      ReaderClient:{trust:Promise.resolve(),json:(method,body)=>({method,body}),rememberSources:async()=>{},rememberedSource:async()=>false,
        request:async(_d,p)=>({json:async()=>p==="capabilities"?{protocol:1,import_profile:"reader-chat-v1",capture:true,resumable_capture:true,source_lookup:true}:
          p==="projects"?projects:p==="sources/status"?{conversation_id:binding}:assert.fail(p)})}});
    env.ReaderStore=env.chrome.storage;
    for(const name of ["progress","routes","source-actions"])vm.runInContext(fs.readFileSync(path.join(__dirname,`../reader/${name}.js`),"utf8"),env);
    return {env,act:(kind,tab=1,id="source-A")=>env.ReaderSourceAction({kind},{tab:{id:tab},documentId:"doc"+tab},"/c/"+id,async()=>{})};
  }
  const w=worker(),sourceKey=await w.env.sourceKey("source-A");
  local.jobs=[{device:"device",key,iid,sourceKey,mode:"save",phase:"attention",active:false,recoveryAction:"recapture",intent:{...intent},
    diagnostic:{category:"server",stage:"commit",code:"TASK_FAILED",recovery:"system_support"}}];
  return {...w,local,session,phases,worker,observed,setBinding:x=>binding=x,setProjects:x=>projects=x};
}
test("two tabs reserve one durable child of the failed full import; restart and the child's failure cannot repeat it",async()=>{
  const f=await fixture(),both=await Promise.all([f.act("start-recovery"),f.worker().act("start-recovery",2)]);
  const issued=both.filter(r=>r.ticket);assert.equal(issued.length,1);
  const child=f.local.jobs[1],ticket=f.session["ticket:"+issued[0].ticket];
  assert.equal(f.local.jobs[0].recaptureUsed,true);assert.equal(f.local.jobs[0].replacedBy,child.key);
  assert.equal(child.replacementOf,key);assert.equal(issued[0].textOnly,true);
  assert.equal(ticket.project,project);assert.deepEqual(ticket.expected,intent);
  assert.doesNotMatch(JSON.stringify(issued[0]),new RegExp(project+"|"+intent.scope+"|"+iid));
  for(const k of Object.keys(f.session))delete f.session[k];
  assert.equal((await f.worker().act("start-recovery")).ticket,undefined);
  Object.assign(child,{phase:"attention",recoveryAction:"recapture",active:false,iid:crypto.randomUUID()});
  assert.equal((await f.worker().act("start-recovery")).ticket,undefined);
  assert.equal(f.local.jobs.length,2);
});
test("missing old target, authorization/selection changes and incomplete or special jobs cannot start a fresh automatic capture",async()=>{
  for(const change of [f=>delete f.local.jobs[0].intent,f=>f.local.jobs[0].intent.user="other",
    f=>f.local.jobs[0].phase="cancelled",f=>f.local.jobs[0].mode="append",f=>f.local.jobs[0].review={partial:true},
    f=>f.local.jobs[0].receiptIssue={category:"network"},f=>f.local.jobs[0].partial=true,
    f=>f.local.jobs[0].contentDecision=true,f=>f.local.jobs[0].intent.branch="unknown",
    f=>f.setBinding(crypto.randomUUID()),f=>f.setProjects([])]){
    const f=await fixture();change(f);assert.equal((await f.act("start-recovery")).ticket,undefined);
    assert.equal(f.local.jobs.length,1);assert.deepEqual(f.session,{});
  }
});
test("an old task with no target needs an explicit choice; external cancellation or a delayed commit never creates a new ticket on observation",async()=>{
  const f=await fixture();delete f.local.jobs[0].intent;
  assert.equal((await f.act("source-state")).chooseTarget,true);
  f.phases.push(j=>{j.phase="cancelled";j.recoveryAction=null;});
  assert.equal((await f.act("start")).state,"cancelled");assert.deepEqual(f.session,{});
  assert.equal((await f.act("source-state")).state,"cancelled");
  assert.equal((await f.act("start-recovery")).ticket,undefined);
  assert.ok((await f.act("start",2,"source-B")).ticket);assert.ok((await f.act("start")).ticket);
  const late=await fixture();late.phases.push(j=>Object.assign(j,{phase:"done",result:{completeness:"complete"}}));
  assert.equal((await late.act("start")).state,"previous");assert.deepEqual(late.session,{});
});
