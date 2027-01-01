// Real host/reducer/upload code with in-memory OPFS, locks and HTTP responses only.
const test=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),vm=require("node:vm"),path=require("node:path");
const {webcrypto}=require("node:crypto");
const device="00000000-0000-4000-8000-000000000001",key="00000000-0000-4000-8000-000000000002";
const iid="00000000-0000-4000-8000-000000000003",cid="00000000-0000-4000-8000-000000000004";
const batch="00000000-0000-4000-8000-000000000005";
const stats={sourceBytes:70,sourcePages:2,indexedNodes:4,messageCount:2,textBytes:12,
  assetBytes:5,filesStarted:2,filesSucceeded:1,filesFailed:1,filesDiscovered:2,filesTotal:2,unresolvedResources:3,packageBytes:3};
const turn=()=>new Promise(r=>setImmediate(r));

test("a scoped batch click survives 503, a read-only observation and host restart; two ticks commit once",async()=>{
  const sourceKey="b".repeat(64),scope="c".repeat(64),receipt="a".repeat(64);
  const approval={version:1,device,user:"synthetic",scope,key,sourceKey,project:null,existing:null,textOnly:false,rebind:null};
  const patch={iid,phase:"received",active:true,packageReady:false,mode:"save",sourceKey,approval};
  let writes=0,reads=0;
  const response=async(route,opts)=>{
    if(route==="imports/"+iid+"/commit"){assert.deepEqual(JSON.parse(opts.body),{receipt});writes++;return Response.json({id:iid,status:"queued"});}
    if(route==="imports/"+iid&&++reads===1)return new Response(null,{status:503});
    return Response.json(writes?{id:iid,status:"committed",conversation_id:cid,result:{version:1,action:"created",completeness:"complete"}}:
      {id:iid,status:"previewed",review:{action:"new",receipt,source_key:sourceKey,project_id:null,conversation_id:null,partial:false,live_share:false}});
  };
  const before=await environment({patch,response});await before.tick();assert.equal(before.job().phase,"check");
  const after=await environment({patch:before.job(),response});await after.command("observe");assert.equal(writes,0);
  await Promise.all([after.tick(),after.tick()]);await after.tick();assert.equal(writes,1);assert.equal(after.job().phase,"done");
});

test("normal single-chat header persists the click; 503 and restart still append exactly once",async()=>{
  const sourceKey="b".repeat(64),scope="c".repeat(64),branch="d".repeat(64);
  const sourceSnapshot={version:1,scope,count:5,digest:"e".repeat(64)};
  const capturing=await environment({patch:{batch:null,phase:"reading",packageReady:false},
    ticket:{batch:null,sourceKey,user:"owner",existing:cid,project:null,textOnly:false}});
  capturing.env.ReaderArchive={writer:async()=>({})};let send;const acks=[];
  capturing.connect({name:"reader:"+key,sender:{url:"https://chatgpt.com/c/synthetic",tab:{id:1},frameId:0,documentId:"synthetic"},
    onMessage:{addListener:f=>send=f},onDisconnect:{addListener(){}},postMessage:m=>acks.push(m),disconnect(){}});
  await send({op:"hello"});await send({op:"header",id:"synthetic",title:"synthetic",scope,branch,lineage:"tree",snapshot:sourceSnapshot});
  assert(!acks.at(-1).error);assert.equal(capturing.job().approval.key,key);
  assert.deepEqual(capturing.job().sourceSnapshot,sourceSnapshot);
  let reads=0,commits=0;
  const response=(route,opts)=>{
    if(route.endsWith("/commit")){commits++;assert.deepEqual(JSON.parse(opts.body),{receipt:"R"});return Response.json({});}
    if(++reads===1)return new Response(null,{status:503});
    return Response.json(commits?{id:iid,status:"committed",conversation_id:cid,source_digest:"f".repeat(64),result:{version:1,action:"appended",added_messages:2,completeness:"complete"}}:
      {id:iid,status:"previewed",review:{action:"append",receipt:"R",conversation_id:cid,project_id:null,source_key:sourceKey,partial:false,live_share:false}});
  };
  const before=await environment({patch:{...capturing.job(),iid,phase:"received",active:true,packageReady:false},response});
  await before.tick();assert.equal(before.job().phase,"check");
  const after=await environment({patch:before.job(),response});await after.command("observe");assert.equal(commits,0);
  await Promise.all([after.tick(),after.tick()]);await after.tick();assert.equal(commits,1);
  assert.equal(after.job().result.added_messages,2);assert.equal(after.job().savedSourceDigest,"f".repeat(64));
});

test("orphan target choice is read-only during observation; explicit private choice is remembered and committed once",async()=>{
  const sourceKey="b".repeat(64),target={id:cid,proof:"d".repeat(64),title:"Synthetic copy",messages:3};
  const approval={version:1,device,user:"owner",scope:"c".repeat(64),key,sourceKey,project:null,existing:null,textOnly:false};
  let choices=0,commits=0;
  const conflict={action:"conflict",reason:"other_source_record",receipt:"C",targets:[target],source_key:sourceKey,project_id:null,partial:false,live_share:false};
  const selected={...conflict,action:"append",receipt:"A",conversation_id:cid,previous:3,messages:5,recovered_target:true,target_proof:target.proof};
  const e=await environment({patch:{iid,phase:"review",review:conflict,active:false,packageReady:false,sourceKey,approval},response(route,opts){
    if(route.endsWith("/target")){choices++;assert.deepEqual(JSON.parse(opts.body),{target:cid,proof:target.proof});return Response.json({review:selected});}
    if(route.endsWith("/commit")){commits++;assert.equal(JSON.parse(opts.body).receipt,"A");return Response.json({});}
    return Response.json(commits?{id:iid,status:"committed",conversation_id:cid,result:{version:1,action:"appended",added_messages:2,completeness:"complete"}}:
      {id:iid,status:"previewed",review:choices?selected:conflict});
  }});
  await e.command("observe");assert.equal(choices+commits,0);
  await e.command("target",key,{target:cid,proof:target.proof,receipt:"C"});
  assert.equal(e.job().approval.existing,cid);await e.tick();assert.equal(choices,1);assert.equal(commits,1);assert.equal(e.job().phase,"done");
  const invalid=await environment({patch:{iid,phase:"review",review:conflict,active:false,packageReady:false,sourceKey,
    approval:{...approval,project:cid}}});
  await assert.rejects(invalid.command("target",key,{target:cid,proof:target.proof,receipt:"C"}));
  assert.equal(invalid.calls.length,0,"a mismatched source/destination approval cannot authorize target recovery");
});

test("a lost target-choice reply resumes the persisted choice without selecting or committing twice",async()=>{
  const sourceKey="b".repeat(64),proof="d".repeat(64),targetChoice={id:cid,proof,receipt:"old",accept_partial:false,accept_share:false};
  const approval={version:1,device,user:"owner",scope:"c".repeat(64),key,sourceKey,project:null,existing:null,textOnly:false};
  let commits=0;
  const e=await environment({patch:{iid,phase:"check",active:false,packageReady:false,sourceKey,approval,targetChoice},response(route){
    assert(!route.endsWith("/target"),"the acknowledged choice must be read, not repeated");
    if(route.endsWith("/commit")){commits++;return Response.json({});}
    return Response.json(commits?{id:iid,status:"committed",conversation_id:cid,result:{version:1,action:"appended",completeness:"complete"}}:
      {id:iid,status:"previewed",review:{action:"append",receipt:"new",conversation_id:cid,source_key:sourceKey,project_id:null,
        recovered_target:true,target_proof:proof,partial:false,live_share:false}});
  }});
  await e.command("observe");assert.equal(commits,0);assert.equal(e.job().approval.existing,cid);
  await Promise.all([e.tick(),e.tick()]);await e.tick();assert.equal(commits,1);assert.equal(e.job().phase,"done");
});

async function environment({accepted=false,patch={},response,server={status:"processing",progress:25},batchPlan=null,ticket={}}={}){
  const body=new Blob(["zip"]),calls=[],listeners=[],writes=[],directories=new Set([key]);let connect;
  let current=device,jobs=[{key,device,batch,sourceKey:"synthetic",phase:"uploading",active:true,packageReady:true,
    binding:{size:3,sha256:"a".repeat(64),project:null,excerpt:false},mode:"save",
    stats:structuredClone(stats),step:{stage:"package",done:3,packageBytes:3},startedAt:1234,finishedAt:null,...patch}];
  const root={async *[Symbol.asyncIterator](){for(const name of directories)yield [name,{}];},
    async removeEntry(name){directories.delete(name);},
    async getDirectoryHandle(name,options){if(options?.create)directories.add(name);if(!directories.has(name))throw Object.assign(Error("synthetic missing file"),{name:"NotFoundError"});
      return {async getFileHandle(){return {async getFile(){return body;}};}};}};
  const tails=new Map(),locks={request(name,options,fn){
    const f=fn||options;
    if(options?.ifAvailable&&tails.has(name))return Promise.resolve(f(null));
    const next=(tails.get(name)||Promise.resolve()).catch(()=>{}).then(()=>f({name}));
    tails.set(name,next);
    return next.finally(()=>{if(tails.get(name)===next)tails.delete(name);});
  }};
  const env=vm.createContext({console,URL,Blob,Response,FormData,TextEncoder,TextDecoder,performance,crypto:webcrypto,
    READER_ORIGIN:"https://reader.example.test",setTimeout,clearTimeout,setInterval(){},clearInterval(){},
    navigator:{storage:{getDirectory:async()=>root},locks},
    fetch:async(url,opts={})=>{
      const route=new URL(url).pathname.replace("/api/extension/v1/","");
      calls.push({route,method:opts.method||"GET"});
      const override=await response?.(route,opts);if(override)return override;
      if(route==="requests/"+key)return Response.json({id:accepted?iid:null});
      if(route==="imports/"+iid)return Response.json(server);
      if(route==="transfers/"+key)return Response.json({size:3,offset:0,chunk_bytes:3});
      if(route==="transfers/"+key+"/chunks")return Response.json({size:3,offset:3});
      if(route==="transfers/"+key+"/finish"){accepted=true;return Response.json({id:iid});}
      throw Error("Unexpected synthetic route");
    },
    chrome:{runtime:{id:"synthetic",getURL:name=>"chrome-extension://synthetic/"+name,
      onConnect:{addListener(fn){connect=fn;}},onMessage:{addListener(fn){listeners.push(fn);}},
      async sendMessage(m){
        let value;
        if(m.op==="jobs")value=structuredClone(jobs);
        else if(m.op==="batch")value=batchPlan;
        else if(m.op==="device")value=current;
        else if(m.op==="ticket")value={attempt:key,sourceKey:"synthetic",device,batch,mode:"save",path:"/c/synthetic",...ticket};
        else if(m.op==="saveJobs"){jobs=structuredClone(m.jobs).filter(j=>j.device===current);writes.push(structuredClone(jobs));}
        else if(m.op==="access")value="synthetic";
        else throw Error("Unexpected synthetic RPC");
        return {value};
      }}}
  });
  for(const name of ["progress.js","upload.js","transfer-state.js","host.js"])
    vm.runInContext(fs.readFileSync(path.join(__dirname,"../reader",name),"utf8"),env,{filename:name});
  await vm.runInContext("initialized",env);
  const command=(op,which=key,extra={})=>new Promise((resolve,reject)=>{
    const message={kind:"panel-host",origin:env.READER_ORIGIN,op,device,key:which,...extra};
    for(const fn of listeners)if(fn(message,{id:"synthetic",url:"chrome-extension://synthetic/panel.html"},
      r=>r.error?reject(Error(r.error)):resolve(r)))break;
  });
  return {env,calls,writes,directories,job:()=>jobs[0],all:()=>jobs,command,connect,
    stage:(j)=>{jobs.push(structuredClone(j));directories.add(j.key);},
    tick:()=>vm.runInContext("tick()",env),setDevice:d=>{current=d;},
    evaluate:code=>vm.runInContext(code,env),async settled(){await turn();await locks.request("reader-jobs",()=>{});}};
}
test("one failed capture retires its directory only once across disconnect, catch and finally",async()=>{
  for(const opened of [true,false]){
    const e=await environment({patch:{phase:"source-starting",active:false,packageReady:false,binding:null}});
    const root=await e.evaluate("root");
    const unavailable=()=>Object.assign(Error("staging-folder"),{code:"STAGING_FOLDER_UNAVAILABLE"});
    let removed=0,send,close;
    const erase=root.removeEntry;
    root.removeEntry=async name=>{removed++;await erase(name);};
    if(!opened){
      // An existing binding that refused the open still owns its bytes.
      e.directories.add(key);
      root.getDirectoryHandle=async()=>{throw unavailable();};
    }
    e.env.ReaderArchive={writer:async()=>{throw unavailable();}};
    const acks=[];
    e.connect({name:"reader:"+key,sender:{url:"https://chatgpt.com/c/synthetic",tab:{id:1},frameId:0,documentId:"synthetic"},
      onMessage:{addListener:f=>send=f},onDisconnect:{addListener:f=>close=f},postMessage:m=>acks.push(m),disconnect:()=>close()});
    await send({op:"hello"});
    if(opened){
      assert.equal(acks.at(-1).ok,true);
      await send({op:"header",id:"synthetic",lineage:"list",title:"synthetic"});
    }
    await e.settled();
    assert.equal(e.job().phase,"capture-interrupted");
    assert.equal(e.job().diagnostic.code,"STAGING_FOLDER_UNAVAILABLE");
    assert.equal(removed,opened?1:0);
    assert.equal(e.directories.has(key),!opened);
    assert.equal(e.evaluate(`live.has("${key}")`),false);
    assert.deepEqual(e.calls,[]);
  }
});

test("an offline selection verifies its live original before updating; a later deletion never acquires rebind permission",async()=>{
  const sourceRef="offline-source",sourceKey=require("node:crypto").createHash("sha256").update("Reader source v1\0"+sourceRef).digest("hex");
  const approval={version:1,device,user:"owner",scope:"archive",key,sourceKey,project:null,existing:null,textOnly:false,lookupPending:true,sourceRef,rebind:null};
  for(const cleared of [false,true]){
    let checks=0,commits=0;
    const e=await environment({patch:{iid,phase:"received",active:true,packageReady:false,mode:"save",sourceKey,approval},
      response(route,opts){
        if(route==="sources/status"){checks++;assert.deepEqual(JSON.parse(opts.body),{source_id:sourceRef});return Response.json({conversation_id:cid});}
        if(route.endsWith("/commit")){commits++;assert.deepEqual(JSON.parse(opts.body),{receipt:"R"});return Response.json({id:iid,status:"queued"});}
        return Response.json({id:iid,status:"previewed",review:{source_key:sourceKey,project_id:null,receipt:"R",partial:false,live_share:false,
          ...(cleared?{action:"conflict",reason:"cleared_target",conversation_id:null,cleared_generation:"a".repeat(64)}:{action:"append",conversation_id:cid})}});
      }});
    await e.command("observe");assert.equal(commits,0);
    await e.tick();assert.equal(commits,cleared?0:1);assert.equal(checks,cleared?0:1);
    assert.equal(e.job().phase,cleared?"review":"queued");
  }
});
test("source stop reaches the real host ledger with trailing counts; no raw reason, false resume or upload",async()=>{
  for(const [code,category,status] of [["SOURCE_PAGE_INVALID","source"],["SOURCE_BRANCH_UNVERIFIED","source"],
    ["SOURCE_ATTACHMENT_FAILED","source"],["SOURCE_FORMAT_INVALID","source"],["SOURCE_HTTP_FAILED","permission",403],
    ["NETWORK_UNAVAILABLE","network"],["CAPTURE_CANCELLED","cancelled"],["arbitrary private text","source"]]){
    const e=await environment({patch:{phase:"source-starting",packageReady:false,binding:null,stats:{},step:null}});
    let send,close;const acks=[];
    e.connect({name:"reader:"+key,sender:{url:"https://chatgpt.com/c/synthetic",tab:{id:1},frameId:0,documentId:"synthetic"},
      onMessage:{addListener:f=>send=f},onDisconnect:{addListener:f=>close=f},postMessage:m=>acks.push(m),disconnect(){}});
    await send({op:"hello"});await send({op:"observe",step:{stage:"index",done:3,sourceBytes:70}});
    await send({op:"observe",step:{stage:"index",done:9,sourceBytes:89,sourcePages:2}});
    await send({op:"source-stop",diagnostic:{code,status,category:"server",recovery:"retry_existing",message:"private payload"}});
    close();await e.settled();
    assert.ok(acks.some(m=>m.op==="source-stopped"));const j=e.job();
    assert.equal(j.phase,category==="cancelled"?"cancelled":"capture-interrupted");assert.equal(j.active,false);
    assert.equal(j.diagnostic.code,code.startsWith("arbitrary")?"SOURCE_READ_FAILED":code);
    assert.equal(j.diagnostic.stage,"index");assert.equal(j.diagnostic.category,category);assert.equal(j.diagnostic.status,status);
    assert.equal(j.step.done,9);assert.equal(j.stats.indexedNodes,9);assert.equal(j.stats.sourceBytes,89);assert.equal(j.stats.sourcePages,2);
    assert.doesNotMatch(JSON.stringify(j),/private|retry_existing/);assert.deepEqual(e.calls,[]);assert.equal(e.directories.has(key),false);
  }
});

test("restored sealed and batch-owned jobs retain counters/times/step while receipt reconciliation prevents retransmission",async()=>{
  const e=await environment({accepted:true,batchPlan:{id:batch}});
  await e.tick();
  assert.deepEqual(e.calls.map(c=>c.route),["requests/"+key]);
  assert.equal(e.job().phase,"received");assert.equal(e.job().batch,batch);
  assert.equal(e.job().startedAt,1234);assert.equal(e.job().finishedAt,null);
  assert.equal(e.job().step.stage,"package");
  assert.deepEqual(e.job().stats,{...stats,uploadBytes:3});
  assert.equal(e.job().packageReady,false);assert.equal(e.directories.has(key),false);
});

test("pause/resume preserves totals and startedAt, drains pending progress, and does not erase the received step",async()=>{
  const e=await environment();await e.tick();
  assert.equal(e.job().phase,"upload-paused");
  assert.deepEqual(e.job().stats,stats);assert.equal(e.job().startedAt,1234);
  assert.ok(Number.isSafeInteger(e.job().finishedAt));
  await e.command("check");await e.settled();
  assert.equal(e.job().phase,"received");assert.equal(e.job().finishedAt,null);
  assert.equal(e.job().stats.uploadBytes,3);assert.equal(e.job().stats.sourceBytes,70);
  assert.equal(e.job().step.stage,"upload");assert.equal(e.job().step.done,3);
  const count=e.writes.length;await new Promise(r=>setTimeout(r,20));
  assert.equal(e.writes.length,count,"close drains writes; a timer cannot write after the transition");
});

test("host aggregates before display throttling and seals a stopped record without raw diagnostic data",async()=>{
  const e=await environment({patch:{phase:"reading",packageReady:false,binding:null,stats:{},step:null}});
  await e.evaluate(`globalThis.report=displayProgress("${key}","${device}");
    report.update({stage:"source",done:100,sourceBytes:100,sourcePages:1});
    report.update({stage:"index",done:5});
    report.update({stage:"asset",files:1,done:4,assetBytes:4,filesStarted:1});
    report.update({stage:"asset",files:2,done:3,assetBytes:7,filesStarted:2,filesSucceeded:1});
    report.update({stage:"messages",done:2,messageCount:2,textBytes:12,filesFailed:1});
    report.close();`);
  await e.evaluate(`ledger("${key}",{phase:"capture-interrupted",active:false,
    diagnostic:{category:"source",stage:"source",code:"CAPTURE_INTERRUPTED",message:"private",key:"private"}})`);
  assert.deepEqual(e.job().stats,{sourceBytes:100,sourcePages:1,indexedNodes:5,
    assetBytes:7,filesStarted:2,filesSucceeded:1,filesFailed:1,messageCount:2,textBytes:12});
  assert.equal(e.job().step.stage,"messages");
  assert.deepEqual(e.job().diagnostic,{category:"source",stage:"source",code:"CAPTURE_INTERRUPTED"});
  assert.ok(Number.isSafeInteger(e.job().finishedAt));assert.equal(e.job().startedAt,1234);
});

test("stale device progress cannot recreate an old task or alter the next account",async()=>{
  const e=await environment();
  await e.evaluate(`globalThis.report=displayProgress("${key}","${device}");
    report.update({stage:"source",done:1,sourceBytes:1});`);
  await e.settled();e.setDevice(null);
  await e.evaluate(`report.update({stage:"source",done:2,sourceBytes:2});report.close();`);
  assert.equal(e.writes.at(-1)[0].stats.sourceBytes,70);
  assert.equal(e.all().length,1,"no saveJobs call runs on behalf of the detached owner");
});

test("safe HTTP conflict diagnostics retain the exact package and never store server detail",async()=>{
  const e=await environment({patch:{active:false,phase:"upload-paused"},response(route,opts){
    if(route==="transfers/"+key&&opts.method==="POST")
      return Response.json({detail:{code:"READER_TRANSFER_OFFSET",message:"private secret",source_id:"private"}},{status:409});
  }});
  await e.command("check");
  assert.equal(e.job().packageReady,true);assert.ok(e.job().binding);assert.equal(e.directories.has(key),true);
  assert.deepEqual(e.job().diagnostic,{category:"conflict",stage:"upload",status:409,code:"READER_TRANSFER_OFFSET"});
  assert.equal(e.job().stats.sourceBytes,70);assert.ok(Number.isSafeInteger(e.job().finishedAt));
  assert.doesNotMatch(JSON.stringify(e.job().diagnostic),/private|secret/);
  assert.equal(e.calls.some(c=>c.route.endsWith("/chunks")),false);
});

test("legacy jobs without metrics remain resumable; server progress, failures and completion retain transport facts",async()=>{
  const legacy=await environment({patch:{stats:undefined,startedAt:undefined,step:{stage:"package",done:3}}});
  await legacy.tick();await legacy.command("check");
  assert.equal(legacy.job().phase,"received");assert.equal(legacy.job().stats.uploadBytes,3);
  assert.ok(Number.isSafeInteger(legacy.job().startedAt));
  assert.equal("sourceBytes" in legacy.job().stats,false,"unknown legacy counters are not invented");
  const base={iid,packageReady:false,binding:null,phase:"received",stats:{...stats,uploadBytes:3}};
  const running=await environment({patch:base,server:{status:"processing",progress:100}});
  await running.tick();
  assert.equal(running.job().phase,"processing");assert.equal(running.job().stats.serverProgress,100);
  assert.equal(running.job().finishedAt,null);
  const failed=await environment({patch:base,server:{status:"failed",error:"private",progress:10}});
  await failed.tick();
  assert.equal(failed.job().phase,"attention");assert.deepEqual(failed.job().stats,base.stats);
  assert.deepEqual(failed.job().diagnostic,{category:"server",stage:"server"});
  assert.ok(Number.isSafeInteger(failed.job().finishedAt));
  const complete=await environment({patch:base,server:{status:"committed",conversation_id:cid,
    result:{version:1,completeness:"partial"},title:"synthetic title"}});
  await complete.tick();
  assert.equal(complete.job().phase,"done");assert.equal(complete.job().result.completeness,"partial");
  assert.deepEqual(complete.job().stats,base.stats);assert.equal(complete.job().startedAt,1234);
  assert.ok(Number.isSafeInteger(complete.job().finishedAt));assert.equal(complete.job().diagnostic,null);
});

test("startup/tick retain stopped diagnostics and restore only safe backend failure recovery",async()=>{
  const diagnostic={category:"protocol",stage:"upload",code:"UPLOAD_OFFSET_INVALID"};
  const e=await environment({patch:{active:false,phase:"upload-paused",finishedAt:2345,diagnostic}});
  await e.tick();
  assert.deepEqual(e.job().diagnostic,diagnostic);assert.deepEqual(e.job().stats,stats);
  assert.equal(e.job().finishedAt,2345);assert.deepEqual(e.calls,[]);
  const backend=await environment({patch:{iid,packageReady:false,binding:null,phase:"received"},
    server:{status:"failed",failure:{code:"READER_PACKAGE_INVALID",stage:"archive",recovery:"retry_existing",message:"private"}}});
  await backend.tick();
  assert.deepEqual(backend.job().diagnostic,{category:"server",code:"READER_PACKAGE_INVALID",stage:"archive",recovery:"system_support"});
  const failed=structuredClone(backend.job());await backend.tick();
  assert.deepEqual(backend.job(),failed,"inactive failure is not overwritten by a later poll");
  const interrupted=await environment({patch:{phase:"reading",packageReady:false,binding:null,
    step:{stage:"asset",done:2,files:1},stats:{assetBytes:2,filesStarted:1}}});
  await interrupted.tick();
  assert.equal(interrupted.job().phase,"capture-interrupted");
  assert.deepEqual(interrupted.job().diagnostic,{category:"source",stage:"asset",code:"CAPTURE_INTERRUPTED"});
  assert.equal(interrupted.job().stats.assetBytes,2);
});

test("append status check is read-only even on retry, applies measured results, and cannot invent completeness or waits",async()=>{
  const patch={mode:"append",iid,phase:"append-ready",active:false,packageReady:false,binding:null};
  for(const [fields,expected,active,result] of [
    [{status:"committed"},"append-complete",false,null],
    [{status:"committed",result:{added:2,skipped:1,partial:true,private:"ignore"}},"append-complete",false,{added:2,skipped:1,partial:true}],
    [{status:"committed",result:{created:true,added:1,skipped:0,partial:false,target:"private",new_project_id:"private"}},"append-complete",false,{created:true,added:1,skipped:0,partial:false}],
    [{status:"committed",result:{created:"true",added:1,skipped:0,partial:false}},"append-complete",false,{added:1,skipped:0,partial:false}],
    [{status:"committed",result:{added:null,skipped:0,partial:false}},"append-complete",false,null],
    [{status:"queued",phase:"waiting_resources",progress:16,wait:{reason:"UPLOAD_QUEUE_FULL",remaining_seconds:10}},"resource-wait",true,null],
    [{status:"queued",phase:"waiting_resources",progress:16,wait:{reason:"UPLOAD_MEMORY_PRESSURE",waited_seconds:3601,
      next_retry_at:"2026-12-27T08:30:00+08:00",private:"ignore"}},"resource-wait",true,null],
    [{status:"queued",phase:"waiting_resources",progress:150,wait:{reason:"private"}},"processing",true,null],
    [{status:"failed",failure:{code:"APPEND_REVIEW_CHANGED",stage:"commit",recovery:"review_in_reader"}},"append-attention",false,null],
  ]){
    const e=await environment({patch,server:{mode:"selective_append",...fields}});
    await e.command("check");
    assert.deepEqual(e.calls,[{route:"imports/"+iid,method:"GET"}]);assert.equal(e.job().phase,expected);
    assert.equal(e.job().active,active);assert.deepEqual(e.job().appendResult,result);
    if(expected==="resource-wait")assert.equal(e.job().stats.serverProgress,16);
    if(fields.status==="failed")assert.equal(e.job().diagnostic.recovery,"review_in_reader");
    assert.doesNotMatch(JSON.stringify(e.job()),/private|ignore/);
  }
});
test("host enables bounded network recovery and clears its transient diagnostic only after the accepted receipt",async()=>{
  let offset=0,losses=0;
  const e=await environment({patch:{active:false,phase:"upload-paused"},response(route,opts){
    if(route==="transfers/"+key&&opts.method==="POST")return Response.json({size:3,offset,chunk_bytes:3});
    if(route==="transfers/"+key+"/chunks"){
      offset=3;if(!losses++){throw TypeError("Synthetic lost durable acknowledgement");}
    }
  }});
  await e.command("check");
  assert.equal(e.job().phase,"received");assert.equal(e.job().stats.uploadBytes,3);assert.equal(e.job().diagnostic,null);
  assert.ok(e.writes.some(list=>list[0]?.diagnostic?.category==="network"));
  assert.equal(e.calls.filter(c=>c.route.endsWith("/chunks")).length,1);
  assert.equal(e.calls.filter(c=>c.route.endsWith("/finish")).length,1);
});

test("observing a stopped import applies external cancellation and never commits a ready preview",async()=>{
  const patch={iid,active:false,phase:"attention",packageReady:false,binding:null,
    diagnostic:{category:"server",stage:"commit",code:"TASK_FAILED",recovery:"system_support"}};
  for(const [server,expected] of [
    [{id:iid,status:"canceled",state:"CANCELED"},"cancelled"],
    [{id:iid,status:"committed",conversation_id:cid,result:{version:1,completeness:"complete"}},"done"],
    [{id:iid,status:"previewed",review:{action:"new",receipt:"synthetic"}},"review"]
  ]){
    const e=await environment({patch,server});
    await e.command("observe");
    assert.equal(e.job().phase,expected);
    assert.deepEqual(e.calls,[{route:"imports/"+iid,method:"GET"}]);
  }
});

test("retrying incomplete items observes a generic commit failure without replaying the failed import",async()=>{
  const e=await environment({patch:{iid,packageReady:false,active:false,phase:"attention"},
    server:{id:iid,status:"failed",state:"FAILED",failure:{stage:"commit",code:"TASK_FAILED",recovery:"system_support"}}});
  await e.command("retry");
  assert.equal(e.job().phase,"attention");
  assert.deepEqual(e.calls,[{route:"imports/"+iid,method:"GET"}]);
});

test("A fails then is cancelled in Reader: after host restart B and an explicit fresh A each finish and commit exactly once",async()=>{
  const stopped={id:iid,status:"failed",failure:{code:"TASK_FAILED",stage:"commit",recovery:"system_support"}};
  const first=await environment({patch:{iid,mode:"save",batch:null,packageReady:false,phase:"received"},server:stopped});
  await first.tick();assert.equal(first.job().phase,"attention");assert.equal(first.job().recoveryAction,"recapture");
  const imports=new Map([[iid,{id:iid,status:"canceled"}]]),received=new Map(),keys=[webcrypto.randomUUID(),webcrypto.randomUUID()];
  const finals=new Map();
  const next=await environment({patch:structuredClone(first.job()),response(route,opts){
    const [kind,id,action]=route.split("/");
    if(kind==="requests")return Response.json({id:received.get(id)||null});
    if(kind==="transfers"&&!action)return Response.json({size:3,offset:0,chunk_bytes:3});
    if(kind==="transfers"&&action==="chunks")return Response.json({size:3,offset:3});
    if(kind==="transfers"&&action==="finish"){
      assert(!received.has(id));const importId=webcrypto.randomUUID();received.set(id,importId);
      imports.set(importId,{id:importId,status:"previewed",review:{action:"new",receipt:"preview-"+id}});
      return Response.json({id:importId});
    }
    if(kind==="imports"&&!action)return Response.json(imports.get(id));
    if(kind==="imports"&&action==="commit"){
      assert.equal(JSON.parse(opts.body).receipt,imports.get(id).review.receipt);
      assert(!finals.has(id));const conversation=webcrypto.randomUUID();finals.set(id,conversation);
      imports.set(id,{id,status:"committed",conversation_id:conversation,result:{version:1,action:"created",completeness:"complete"}});
      return Response.json({id,status:"queued"});
    }
    assert.fail("Unexpected route: "+route);
  }});
  await next.tick();assert.equal(next.job().phase,"cancelled");assert.equal(next.calls.length,1);
  for(const [i,k] of keys.entries()){
    next.stage({key:k,device,mode:"save",sourceKey:i?"synthetic":"other",phase:"upload-paused",active:false,
      packageReady:true,binding:{size:3,sha256:"a".repeat(64),project:null,excerpt:false}});
    await next.command("check",k);await next.tick();await next.tick();
    const j=next.all().find(j=>j.key===k);
    assert.equal(j.phase,"done");assert.equal(j.iid,received.get(k));assert.equal(j.cid,finals.get(j.iid));
    assert.equal(j.result.completeness,"complete");
  }
  assert.equal(next.calls.filter(r=>r.route.endsWith("/finish")).length,2);
  assert.equal(next.calls.filter(r=>r.route.endsWith("/commit")).length,2);
  assert.equal(next.calls.filter(r=>r.route.includes(iid)&&r.method!=="GET").length,0);
});

test("receipt outage, forbidden access and a late reply keep the original request without reopening transfer or approval",async()=>{
  let status=503;
  const e=await environment({patch:{iid,active:false,phase:"attention",packageReady:false,diagnostic:{category:"server",stage:"commit",code:"TASK_FAILED"}},
    response(){return status?new Response(null,{status}):Response.json({id:iid,status:"committed",conversation_id:cid,result:{version:1,completeness:"complete"}});}});
  for(const code of [503,403,404]){
    status=code;await e.command("observe");assert.equal(e.job().phase,"attention");assert.equal(e.job().iid,iid);
    assert.deepEqual(e.job().diagnostic,{category:"server",stage:"commit",code:"TASK_FAILED"});
    assert.equal(e.job().receiptIssue.status,code);
  }
  status=0;await Promise.all([e.command("observe"),e.command("observe")]);
  assert.equal(e.job().phase,"done");assert.equal(e.job().receiptIssue,null);assert.equal(e.calls.length,4);
  assert.ok(e.calls.every(r=>r.method==="GET"));
});

test("a previously stopped job observed in progress cannot auto-approve a later clean preview",async()=>{
  const server={id:iid,status:"processing"};
  const e=await environment({patch:{iid,phase:"attention",active:false,packageReady:false},server});
  await e.command("observe");assert.equal(e.job().reviewOnly,true);
  Object.assign(server,{status:"previewed",review:{action:"new",receipt:"late"}});
  await e.tick();await e.tick();assert.equal(e.job().phase,"review");
  assert.ok(e.calls.every(r=>r.method==="GET"));
});

test("more than twelve unresolved receipts survive history trimming and an unrelated active import takes priority over cold receipt reads",async()=>{
  const active=webcrypto.randomUUID(),activeId=webcrypto.randomUUID();
  const e=await environment({patch:{batch:null,iid,phase:"attention",packageReady:false,active:false},response(route){
    const id=route.split("/")[1];assert.ok(route.startsWith("imports/"));
    return Response.json(id===activeId?{id,status:"committed",conversation_id:cid}:{id,status:"failed",failure:{code:"TASK_FAILED",stage:"commit",recovery:"system_support"}});
  }});
  for(let n=0;n<16;n++)e.stage({key:webcrypto.randomUUID(),device,mode:"save",iid:webcrypto.randomUUID(),sourceKey:"old-"+n,phase:"attention",active:false});
  e.stage({key:active,device,mode:"save",iid:activeId,sourceKey:"fresh-B",phase:"received",active:true});
  await e.tick();
  assert.equal(e.calls[0].route,"imports/"+activeId);assert.equal(e.all().find(x=>x.key===active).phase,"done");
  assert.equal(e.all().length,18);assert.equal(e.calls.length,4);assert.ok(e.calls.every(c=>c.method==="GET"));
  await e.tick();assert.equal(e.calls.length,7);assert.equal(new Set(e.calls.map(c=>c.route)).size,7);
});

test("after host restart two locally queued packages retain their bindings and upload serially without another click",async()=>{
  const other=webcrypto.randomUUID(),otherId=webcrypto.randomUUID(),finish=[],started=new Set();
  let inFlight=0,maxInFlight=0;
  const accepted=new Map(),e=await environment({patch:{phase:"upload-wait",active:true},response(route,opts){
    const [kind,k,part]=route.split("/");
    if(kind==="requests")return Response.json({id:accepted.get(k)||null});
    if(kind==="imports")return Response.json({id:k,status:"committed",conversation_id:k});
    if(kind!=="transfers")return;
    if(!part){assert.equal(opts.method,"POST");assert.ok(!started.has(k));started.add(k);
      maxInFlight=Math.max(maxInFlight,++inFlight);return Response.json({size:3,offset:0,chunk_bytes:3});}
    if(part==="chunks")return Response.json({size:3,offset:3});
    if(part==="finish"){inFlight--;finish.push(k);const id=k===key?iid:otherId;accepted.set(k,id);return Response.json({id});}
  }});
  e.stage({...e.job(),key:other,sourceKey:"second-source"});
  await Promise.all([e.tick(),e.tick()]);await e.tick();await e.tick();
  assert.deepEqual(finish,[key,other]);assert.equal(maxInFlight,1);
  assert.deepEqual(e.all().map(j=>[j.phase,j.iid]),[["done",iid],["done",otherId]]);
});
test("only a genuine other-transfer rejection queues a sealed package and the host finishes it after release",async()=>{
  let blocked=true;
  const e=await environment({patch:{phase:"upload-paused",active:false},response(route,opts){
    if(blocked&&route==="transfers/"+key&&opts.method==="POST")return Response.json({detail:{code:"READER_TRANSFER_PENDING"}},{status:409});
  }});
  await e.command("check");assert.equal(e.job().phase,"other-transfer");assert.equal(e.job().packageReady,true);
  blocked=false;await e.tick();assert.equal(e.job().phase,"received");
  assert.equal(e.calls.filter(r=>r.route.endsWith("/finish")).length,1);
});

test("an expired upload retires stale retry offers without any write or replacement",async()=>{
  for(const mode of ["save","append"]){
    const e=await environment({patch:{iid,mode,phase:"received",packageReady:false,active:true},response(route){
      assert.equal(route,"imports/"+iid);
      return Response.json({id:iid,status:"failed",state:"FAILED",phase:"source_expired",
        ...(mode==="append"?{mode:"selective_append"}:{}),
        failure:{code:"IMPORT_SOURCE_EXPIRED",stage:"file",recovery:"check_source"}});
    }});
    await e.tick();await e.tick();await e.command("retry");
    assert.equal(e.job().diagnostic.code,"IMPORT_SOURCE_EXPIRED");
    assert.equal(e.job().phase,mode==="append"?"append-attention":"attention");
    assert.ok(!e.job().active&&!e.job().recoveryAction&&!e.job().review);
    assert.equal(e.calls.filter(r=>r.method!=="GET").length,0);
  }
});
test("disk and account pressure keep the receipt and wait for a deliberate retry",async()=>{
  for(const code of ["IMPORT_STORAGE_FULL","ACCOUNT_STORAGE_EXCEEDED"]){
    let retries=0;
    const e=await environment({patch:{iid,phase:"received",packageReady:false,active:true},response(route){
      if(route==="capabilities")return Response.json({import_retry:true});
      if(route==="imports/"+iid+"/retry"){retries++;return Response.json({id:iid,status:"analyzing"});}
      assert.equal(route,"imports/"+iid);
      return Response.json(retries?{id:iid,status:"analyzing"}:{id:iid,status:"failed",
        failure:{code,stage:"commit",recovery:code==="IMPORT_STORAGE_FULL"?"free_storage":"retry_existing",
          space:{remaining_bytes:2,shortage_bytes:3,path:"private"}}});
    }});
    await e.tick();await e.tick();
    assert.equal(retries,0);assert.equal(e.job().recoveryAction,"retry");
    assert.equal(e.job().diagnostic.stage,"commit");
    assert.deepEqual(e.job().diagnostic.space,code==="ACCOUNT_STORAGE_EXCEEDED"?{remaining_bytes:2,shortage_bytes:3}:undefined);
    assert.doesNotMatch(JSON.stringify(e.job()),/private/);
    await e.command("retry");
    assert.equal(retries,1);assert.equal(e.job().iid,iid);assert.equal(e.job().phase,"processing");
    assert.equal(e.job().diagnostic,null);
  }
});

test("a viable original analysis retries once across ticks; a cancelled, selective or invalid original never retries",async()=>{
  const base={iid,phase:"attention",active:false,packageReady:false};
  for(const mode of ["healthy","cancelled","append","invalid"]){
    let status=mode==="cancelled"?"canceled":"failed";
    const e=await environment({patch:{...base,mode:mode==="append"?"append":"save"},response(route){
      if(route==="imports/"+iid)return Response.json({id:iid,status,...(mode==="append"?{mode:"selective_append"}:{}),
        failure:{code:mode==="invalid"?"READER_PACKAGE_INVALID":"UPLOAD_QUEUE_TIMEOUT",stage:"analysis",recovery:"retry_existing"}});
      if(route==="capabilities")return Response.json({import_retry:true});
      if(route.endsWith("/retry")){status="processing";return Response.json({id:iid,status});}
    }});
    await e.tick();await Promise.all([e.tick(),e.tick()]);await e.tick();
    assert.equal(e.calls.filter(r=>r.method==="POST").length,mode==="healthy"?1:0);
    if(mode==="healthy"){assert.equal(e.job().retryAttempted,true);assert.equal(e.job().iid,iid);assert.equal(e.job().phase,"processing");}
  }
});
test("a replacement refuses the wrong source account before conversion or a different verified branch before packaging",async()=>{
  for(const problem of ["owner","branch"]){
    const expected={scope:"a".repeat(64),branch:"b".repeat(64)},e=await environment({patch:{phase:"source-starting",packageReady:false},
      ticket:{expected,replacementOf:cid}});
    let send;const acks=[];
    e.connect({name:"reader:"+key,sender:{url:"https://chatgpt.com/c/synthetic",tab:{id:1},frameId:0,documentId:"synthetic"},
      onMessage:{addListener:f=>send=f},onDisconnect:{addListener(){}},postMessage:m=>acks.push(m),disconnect(){}});
    await send({op:"hello"});await send({op:"verify-source",scope:problem==="owner"?"different":expected.scope});
    if(problem==="branch")await send({op:"header",id:"synthetic",title:"synthetic",scope:expected.scope,branch:"c".repeat(64),lineage:"tree"});
    assert.ok(acks.at(-1).error);assert.equal(e.job().diagnostic.code,"SOURCE_BRANCH_UNVERIFIED");
    assert.equal(e.job().phase,"capture-interrupted");assert.deepEqual(e.calls,[]);assert.equal(e.directories.has(key),false);
  }
});
test("before a replacement upload, a late cancellation, commit or changed binding sends zero packages and the effective result follows the original",async()=>{
  for(const condition of ["cancel","committed","retarget","ok"]){
    const child=webcrypto.randomUUID(),childId=webcrypto.randomUUID(),sourceRef="synthetic-A";
    const intent={version:1,user:"owner",scope:"a".repeat(64),branch:"b".repeat(64),project:null,existing:null,textOnly:false};
    const sourceKey=require("node:crypto").createHash("sha256").update("Reader source v1\0"+sourceRef).digest("hex");
    const e=await environment({patch:{iid,sourceKey,intent,replacedBy:child,recaptureUsed:true,phase:"attention",packageReady:false,active:false},
      response(route){
        if(route==="requests/"+child)return Response.json({id:null});
        if(route==="imports/"+iid)return Response.json(condition==="committed"?{id:iid,status:"committed",conversation_id:cid,result:{version:1,completeness:"complete"}}:
          {id:iid,status:condition==="cancel"?"cancelled":"failed",failure:{stage:"commit",code:"TASK_FAILED",recovery:"system_support"}});
        if(route==="sources/status")return Response.json({conversation_id:condition==="retarget"?cid:null});
        if(route==="transfers/"+child)return Response.json({size:3,offset:0,chunk_bytes:3});
        if(route.endsWith("/chunks"))return Response.json({size:3,offset:3});
        if(route.endsWith("/finish"))return Response.json({id:childId});
      }});
    e.stage({key:child,device,mode:"save",sourceKey,sourceRef,intent,replacementOf:key,phase:"upload-paused",active:false,packageReady:true,
      binding:{size:3,sha256:"a".repeat(64),excerpt:false,project:null}});
    await e.command("check",child);
    const j=e.all().find(x=>x.key===child);
    assert.equal(e.calls.filter(r=>r.route.endsWith("/finish")).length,condition==="ok"?1:0);
    const expected={ok:"received",cancel:"superseded",committed:"superseded",retarget:"capture-interrupted"};
    assert.equal(j.phase,expected[condition]);assert.equal(j.packageReady,false);
    if(j.phase==="superseded"){
      assert.equal(j.useOriginal,key);assert.equal(e.job().replacedBy,null);assert.equal(e.job().recaptureUsed,true);
      const effective=e.env.ReaderProgress.effectiveJob(j,e.all());assert.equal(effective.key,key);
      assert.equal(effective.phase,condition==="cancel"?"cancelled":"done");if(condition==="committed")assert.equal(effective.cid,cid);
    }
    if(condition!=="ok")assert.ok(!e.calls.some(r=>r.route.startsWith("transfers/")));
  }
});

test("after a replacement is accepted, a late change or unreadable parent cannot approve its clean preview; an unchanged failed original permits exactly one commit",async()=>{
  for(const condition of ["cancel","done","offline","unchanged"]){
    const child=webcrypto.randomUUID(),childId=webcrypto.randomUUID(),sourceRef="synthetic-A";
    const sourceKey=require("node:crypto").createHash("sha256").update("Reader source v1\0"+sourceRef).digest("hex");
    const intent={version:1,user:"owner",scope:"a".repeat(64),branch:"b".repeat(64),project:null,existing:null,textOnly:false};
    let writes=0;
    const e=await environment({patch:{iid,sourceKey,intent,replacedBy:child,recaptureUsed:true,phase:"attention",packageReady:false,active:false},
      response(route,opts){
        if(route==="imports/"+childId)return Response.json(writes?{id:childId,status:"committed",conversation_id:cid,result:{version:1,completeness:"complete"}}:
          {id:childId,status:"previewed",review:{receipt:"review-child",action:"new"}});
        if(route==="imports/"+iid)return condition==="offline"?new Response(null,{status:503}):Response.json(
          condition==="unchanged"?{id:iid,status:"failed",failure:{stage:"commit",code:"TASK_FAILED",recovery:"system_support"}}:
          condition==="done"?{id:iid,status:"committed",conversation_id:cid}:{id:iid,status:"canceled"});
        if(route==="sources/status")return Response.json({conversation_id:null});
        if(route==="imports/"+childId+"/commit"){assert.equal(JSON.parse(opts.body).receipt,"review-child");writes++;return Response.json({id:childId,status:"queued"});}
        assert.fail("Unexpected route: "+route);
      }});
    e.stage({key:child,device,mode:"save",sourceKey,sourceRef,intent,replacementOf:key,
      phase:"received",iid:childId,active:true,packageReady:false,binding:null});
    await e.tick();await e.tick();
    const j=e.all().find(x=>x.key===child);
    if(condition==="unchanged"){assert.equal(j.phase,"done");assert.equal(writes,1);}
    else{assert.equal(j.phase,"review");assert.equal(j.reviewOnly,true);assert.equal(j.recoveryReview,true);assert.equal(writes,0);
      await e.command("observe",child);assert.equal(writes,0);
      await e.command("check",child,{decision:{receipt:"stale"}});assert.equal(writes,0);}
    assert.ok(!e.calls.some(r=>r.route.startsWith("transfers/")));
  }
});

test("cancelled pre-finish transfer is terminal on a read even without an analysis id; keep device and unblock the source", async()=>{
  for(const phase of ["uploading","upload-paused","other-transfer"]){
    const e=await environment({patch:{active:phase==="uploading",phase},response:route=>route===`requests/${key}`?Response.json({id:null,status:"canceled"}):undefined});
    await e.tick(); assert.equal(e.job().phase,"cancelled");assert.equal(e.job().packageReady,false);assert.equal(e.job().device,device);assert.equal(e.directories.has(key),false);
    assert.equal(e.calls.filter(r=>r.method!=="GET").length,0);assert.equal(await e.evaluate(`ReaderProgress.holdsSource(${JSON.stringify(e.job())})`),false);
  }
});

test("a Task Center stop with retained source is not implicitly resumed or used to block another upload", async()=>{
  let resumed=0;
  const e=await environment({patch:{iid,active:false,phase:'attention',packageReady:false,recoveryAction:'retry'},response(route){
    if(route==='imports/'+iid)return Response.json({id:iid,status:resumed?'processing':'paused',state:resumed?'ANALYZING':'PAUSED',user_paused:!resumed});
    if(route==='capabilities')return Response.json({import_retry:true});
    if(route==='imports/'+iid+'/retry'){resumed++;return Response.json({id:iid});}
  }});
  await e.tick();await e.tick();assert.equal(resumed,0);assert.equal(e.job().recoveryAction,'manual-resume');
  assert.equal(await e.evaluate(`ReaderProgress.holdsSource(${JSON.stringify(e.job())})`),false);
  await e.command('retry');assert.equal(resumed,1);assert.equal(e.job().phase,'processing');
});
