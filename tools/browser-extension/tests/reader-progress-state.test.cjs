// Numeric-only observations. These tests never open a browser or send a request.
const test=require("node:test"),assert=require("node:assert/strict");
require("../reader/progress.js");
require("../reader/upload.js");
require("../reader/transfer-state.js");

test("card milestones use local item counts, not bytes or fabricated percentages, and cannot declare completion",()=>{
  const names=["card-images","card-text","card-render","card-states","native","restore"];
  for(const stage of names){
    const step=ReaderProgress.snapshot({stage,done:1,total:3,title:"private",url:"private"});
    assert.deepEqual(step,{stage,done:1,total:3});
    assert.match(ReaderProgress.describe(step,true),/1 \/ 3/);
    assert.doesNotMatch(ReaderProgress.describe(step,true),/ B|%|已保存|完成|private/);
    assert.deepEqual(ReaderProgress.accumulate({},step),{});
    assert.equal(ReaderProgress.sourceDiagnostic(new Error("private"),stage).stage,stage);
  }
  assert.equal(ReaderProgress.describe({stage:"card-text"},true),"恢复卡片文字");
  assert.equal(ReaderProgress.currentText({phase:"received",step:{stage:"card-render",done:3,total:3}},true),"Reader 已接收");
  const seen=[],report=ReaderProgress.throttle(p=>seen.push(p),60000);
  report.update({stage:"card-render",done:0,total:3});report.update({stage:"card-render",done:2,total:3});
  report.update({stage:"card-states"});report.flush();report.close();
  assert.deepEqual(seen.map(p=>p.stage),["card-render","card-render","card-states"]);
  assert.equal(seen[1].done,2,"last measured count survives the phase change");
});

test("progress retains the legacy step contract and allowlists explicit cumulative measurements",()=>{
  const old={stage:"asset",done:7,total:12,files:2};
  assert.deepEqual(ReaderProgress.snapshot({...old,title:"private",url:"https://private.invalid"}),old);
  const values={sourceBytes:101,sourcePages:2,indexedNodes:6,messageCount:3,textBytes:40,
    assetBytes:19,filesStarted:2,filesSucceeded:1,filesFailed:1,filesDiscovered:4,filesTotal:4,
    unresolvedResources:5,packageBytes:201,uploadBytes:100,serverProgress:55};
  assert.deepEqual(ReaderProgress.snapshot({...old,...values,token:"private"}),{...old,...values});
  const bad=ReaderProgress.snapshot({stage:"source",done:3,total:2,sourceBytes:NaN,sourcePages:-1,
    textBytes:Infinity,assetBytes:1.5,filesTotal:"4",uploadBytes:Number.MAX_SAFE_INTEGER+1,serverProgress:101});
  assert.deepEqual(bad,{stage:"source",done:3});
});

test("source-check byte progress is finite, page-local and distinct from node and transferred byte counts",()=>{
  const step={stage:"index",pages:2,done:64,checkedBytes:16384,checkTotal:1048576};
  assert.deepEqual(ReaderProgress.snapshot({...step,raw:"private",url:"private"}),step);
  assert.match(ReaderProgress.describe(step,true),/核对来源.*第 2 页.*16.0 KiB \/ 1.0 MiB.*64/);
  assert.deepEqual(ReaderProgress.accumulate({},step),{indexedNodes:64});
  for(const [checkedBytes,checkTotal] of [[-1,3],[4,3],[1,Infinity],[1.5,3],["1",3],[1,Number.MAX_SAFE_INTEGER+1]]){
    assert.deepEqual(ReaderProgress.snapshot({stage:"index",checkedBytes,checkTotal}),{stage:"index"});
  }
  assert.deepEqual(ReaderProgress.snapshot({stage:"messages",checkedBytes:1,checkTotal:3}),{stage:"messages"});
});

test("accumulation merges explicit counters, never adds resetting page/file done counters",()=>{
  let stats={};
  for(const step of [
    {stage:"source",pages:1,done:100,sourceBytes:100,sourcePages:1},
    {stage:"index",done:3},
    {stage:"source",pages:2,done:7,sourceBytes:107,sourcePages:2},
    {stage:"index",done:5},
    {stage:"asset",files:1,done:11,assetBytes:11,filesStarted:1,filesDiscovered:2},
    {stage:"asset",files:2,done:2,assetBytes:13,filesStarted:2,filesSucceeded:1},
    {stage:"asset",files:2,done:2,assetBytes:13,filesStarted:2,filesSucceeded:1},
    {stage:"messages",done:1,messageCount:1,textBytes:8,filesFailed:1,unresolvedResources:3}
  ])stats=ReaderProgress.accumulate(stats,step);
  assert.deepEqual(stats,{sourceBytes:107,sourcePages:2,indexedNodes:5,assetBytes:13,
    filesStarted:2,filesDiscovered:2,filesSucceeded:1,messageCount:1,textBytes:8,filesFailed:1,unresolvedResources:3});
  assert.equal("filesTotal" in stats,false,"identified resources do not establish the final total");
  assert.deepEqual(ReaderProgress.accumulate({}, {stage:"asset",files:9,done:123,total:456}),{});
  assert.deepEqual(ReaderProgress.accumulate(stats,{sourceBytes:1,assetBytes:1,indexedNodes:1}),stats);
  assert.equal(ReaderProgress.accumulate(stats,{filesTotal:2}).filesTotal,2);
});

test("restored measurements are sanitized and server offsets/percent are authoritative, not summed",()=>{
  const before=Object.freeze({sourceBytes:10,uploadBytes:9,serverProgress:75,title:"private",id:"private"});
  const next=Object.freeze({uploadBytes:4,serverProgress:20,sourceBytes:8,key:"private",error:"private"});
  assert.deepEqual(ReaderProgress.accumulate(before,next),{sourceBytes:10,uploadBytes:4,serverProgress:20});
  assert.deepEqual(ReaderProgress.accumulate(null,{serverProgress:-1,sourceBytes:Infinity}),{});
  assert.deepEqual(ReaderProgress.accumulate({uploadBytes:4},{uploadBytes:"5"}),{uploadBytes:4});
  assert.deepEqual(ReaderProgress.accumulate({}, {serverProgress:0}),{serverProgress:0});
});

test("throttling carries explicit cumulative counters across superseded updates without inventing old-call metrics",()=>{
  const seen=[],report=ReaderProgress.throttle(step=>seen.push(step),60000);
  report.update({stage:"asset",files:1,done:0,assetBytes:0,filesStarted:1});
  report.update({stage:"asset",files:1,done:11,assetBytes:11,filesSucceeded:1});
  report.update({stage:"asset",files:2,done:0,filesStarted:2});
  report.update({stage:"asset",files:2,done:13,assetBytes:24,filesFailed:1});
  report.update({stage:"messages",done:1,messageCount:1,textBytes:9});
  report.flush();report.close();
  assert.equal(seen.at(-1).assetBytes,24);
  assert.equal(seen.at(-1).filesStarted,2);
  assert.equal(seen.at(-1).filesSucceeded,1);
  assert.equal(seen.at(-1).filesFailed,1);
  assert.equal(seen.at(-1).messageCount,1);
  assert.equal(seen.at(-1).textBytes,9);
  const legacy=[],old=ReaderProgress.throttle(step=>legacy.push(step),60000);
  old.update({stage:"source",done:0});old.update({stage:"index",done:4});old.close();
  assert.deepEqual(legacy,[{stage:"source",done:0},{stage:"index",done:4}]);
});

test("diagnostics are a finite enum projection, never raw messages, identities or arbitrary status/code",()=>{
  assert.deepEqual(ReaderProgress.diagnostic({category:"conflict",stage:"upload",status:409,
    code:"READER_TRANSFER_OFFSET",message:"private",title:"private",key:"private",token:"private",url:"private"}),
  {category:"conflict",stage:"upload",status:409,code:"READER_TRANSFER_OFFSET"});
  assert.deepEqual(ReaderProgress.diagnostic({category:"unknown",stage:"private",status:799,code:"private"}),
    {category:"unknown"});
  assert.equal(ReaderProgress.diagnostic({category:"private",error:"private"}),null);
  assert.equal(ReaderProgress.diagnostic(null),null);
});

test("upload reports only acknowledged bytes, with stable machine codes for impossible receipts",async()=>{
  const file=new Blob(["abc"]),steps=[],calls=[];
  const request=async(route)=>{
    calls.push(route);
    return {json:async()=>calls.length===1?{id:null}:calls.length===2?
      {size:3,offset:1,chunk_bytes:2}:calls.length===3?{size:3,offset:3}:{id:"accepted"}};
  };
  assert.equal((await ReaderUpload({key:"synthetic",file,binding:{size:3},request,report:p=>steps.push(p)})).id,"accepted");
  assert.deepEqual(steps,[{stage:"upload",done:1,total:3,uploadBytes:1},{stage:"upload",done:3,total:3,uploadBytes:3}]);
  let n=0;
  await assert.rejects(ReaderUpload({key:"synthetic",file,binding:{size:3},report(){},
    request:async()=>({json:async()=>++n===1?{}:{size:3,offset:4,chunk_bytes:2}})}),
  e=>e.code==="UPLOAD_RECEIPT_INVALID");
  n=0;
  await assert.rejects(ReaderUpload({key:"synthetic",file,binding:{size:3},report(){},
    request:async()=>({json:async()=>++n===1?{}:n===2?{size:3,offset:0,chunk_bytes:3}:{size:3,offset:2}})}),
  e=>e.code==="UPLOAD_OFFSET_INVALID");
});

test("server progress is bounded and does not certify completion; raw failure detail is never projected",()=>{
  for(const n of [-1,101,Infinity,"80",null]){
    const s=ReaderTransferState({status:"processing",progress:n,error:"private",title:"private"});
    assert.equal(s.phase,"processing");assert.equal(s.percent,null);
    assert.equal("title" in s,false);assert.equal("error" in s,false);
  }
  assert.equal(ReaderTransferState({status:"processing",progress:100}).phase,"processing");
  assert.equal(ReaderTransferState({status:"processing",progress:100}).percent,100);
  assert.equal(ReaderTransferState({status:"queued",progress:0}).percent,0);
  const failure=ReaderTransferState({status:"failed",progress:80,error:"private"});
  assert.equal(failure.active,false);
  assert.deepEqual(failure.diagnostic,{category:"server",stage:"server"});
});

test("nullable backend failure uses finite code/stage/recovery contracts and corruption never requests same-artifact retry",()=>{
  assert.equal(ReaderProgress.failure(null),null);
  for(const recovery of ["retry_existing","free_storage","reconnect","review_in_reader","system_support"]){
    const value={code:"IMPORT_STORAGE_FULL",stage:"file",recovery,details:"private",retryable:true};
    assert.deepEqual(ReaderProgress.failure(value),{category:"server",code:value.code,stage:"file",recovery});
  }
  const invalid={code:"READER_PACKAGE_INVALID",stage:"archive",recovery:"retry_existing",details:"private",key:"private"};
  assert.deepEqual(ReaderProgress.failure(invalid),{category:"server",code:"READER_PACKAGE_INVALID",stage:"archive",recovery:"system_support"});
  assert.deepEqual(ReaderTransferState({status:"failed",failure:invalid}).diagnostic,ReaderProgress.failure(invalid));
  assert.deepEqual(ReaderProgress.failure({code:"PRIVATE",stage:"private",recovery:"retry_existing"}),
    {category:"server",code:"TASK_FAILED",stage:"analysis",recovery:"system_support"});
  assert.deepEqual(ReaderProgress.failure({code:"SOURCE_CHANGED",stage:"private",recovery:"retry_existing"}),
    {category:"server",code:"TASK_FAILED",stage:"analysis",recovery:"system_support"});
});

test("blocked files cannot be replayed and scanner recovery respects the server receipt",()=>{
  for(const code of ["IMPORT_ATTACHMENT_BLOCKED","IMPORT_ATTACHMENT_UNAVAILABLE","IMPORT_SCANNER_UNAVAILABLE"]){
    const receipt={status:"failed",failure:{code,stage:"commit",details:"private",recovery:"retry_existing"}};
    const job=ReaderTransferState(receipt);
    job.recoveryAction=ReaderProgress.recoveryAction(receipt);
    assert.equal(job.diagnostic.code,code);
    assert.doesNotMatch(JSON.stringify(job),/private/);
    assert.match(ReaderProgress.failureLabel(job,true),/附件/);
    assert.match(ReaderProgress.failureLabel(job,false),/attachment/i);
    if(code==="IMPORT_SCANNER_UNAVAILABLE"){
      assert.equal(job.recoveryAction,"retry");
      assert.match(ReaderProgress.failureHelp(job,false),/resume the original/);
      assert.match(ReaderProgress.failureHelp({...job,retryRefused:true},true),/核对原任务/);
      assert.equal(ReaderProgress.recoveryAction({...receipt,mode:"selective_append"}),null);
    }else{
      assert.equal(job.recoveryAction,null);
      assert.equal(job.diagnostic.recovery,"system_support");
      assert.match(ReaderProgress.failureHelp(job,true),/未保存/);
    }
    assert.equal(ReaderProgress.failureHelp({...job,phase:"done"},false),"");
  }
});

test("storage feedback uses the failed stage, safe byte counts and the available recovery",()=>{
  const value={code:"ACCOUNT_STORAGE_EXCEEDED",stage:"commit",recovery:"retry_existing",
    space:{remaining_bytes:12,shortage_bytes:1048576,extra:"private"}};
  const diagnostic=ReaderProgress.failure(value),job={phase:"attention",diagnostic,recoveryAction:"retry"};
  assert.deepEqual(diagnostic.space,{remaining_bytes:12,shortage_bytes:1048576});
  assert.match(ReaderProgress.failureLabel(job,true),/保存.*账户空间不足/);
  assert.match(ReaderProgress.failureHelp(job,false),/12 B.*1\.0 MiB/);
  assert.doesNotMatch(ReaderProgress.failureHelp(job,true),/private/);
  for(const shortage_bytes of [true,"2",-1,0,2**53,3.5]){
    assert.equal(ReaderProgress.failure({...value,space:{remaining_bytes:3,shortage_bytes}}).space,undefined);
  }
  assert.match(ReaderProgress.failureHelp({...job,retryRefused:true},true),/重新选择/);
  assert.equal(ReaderProgress.failureLabel({...job,phase:"done"},true),"");
  assert.equal(ReaderProgress.failureHelp({...job,receiptIssue:{category:"permission"}},true),"");
  const disk={...job,diagnostic:ReaderProgress.failure({code:"IMPORT_STORAGE_FULL",stage:"analysis",recovery:"free_storage"})};
  assert.match(ReaderProgress.failureLabel(disk,false),/Analysis.*server disk/i);
  assert.match(ReaderProgress.failureHelp(disk,true),/管理员/);
  assert.doesNotMatch(ReaderProgress.failureHelp(disk,true),/账户/);
});

test("expiry blocks stale pause, retry and capture hints and keeps excerpts read-only",()=>{
  for(const status of ["paused","failed"]){
    const s={status,user_paused:true,failure:{code:"IMPORT_SOURCE_EXPIRED",stage:"file",recovery:"retry_existing"}};
    const job=ReaderTransferState(s),append=ReaderProgress.appendReceipt({...s,mode:"selective_append"});
    assert.equal(ReaderProgress.recoveryAction(s),null);
    assert.equal(job.diagnostic.recovery,"check_source");
    assert.equal(ReaderProgress.holdsSource(job),false);
    assert.match(ReaderProgress.failureLabel(job,true),/原件已过期/);
    assert.match(ReaderProgress.failureHelp(job,false),/choose.*source/i);
    assert.equal(append.phase,"append-attention");
    assert.match(ReaderProgress.failureHelp(append,true),/重新选择.*核对/);
    assert.equal(ReaderProgress.watchReceipt(append),false);
  }
});

test("resource receipts distinguish queue and memory, without inventing a deadline",()=>{
  const when=new Date(Date.now()+600000),wait={reason:"UPLOAD_QUEUE_FULL",next_retry_at:when.toISOString()};
  const receipt={status:"queued",phase:"waiting_resources",wait};
  for(const job of [ReaderTransferState(receipt),ReaderProgress.appendReceipt({...receipt,mode:"selective_append"})]){
    assert.equal(job.resourceRetryAt,when.getTime());
    assert.ok(ReaderProgress.batchText(job,true).includes(when.toLocaleTimeString("zh-CN")));
    assert.ok(ReaderProgress.currentText(job,false).includes(when.toLocaleTimeString("en-US")));
  }
  for(const stamp of ["private","2020-01-01",null,4]){
    assert.equal(ReaderProgress.retryTime({...receipt,wait:{...wait,next_retry_at:stamp}}),null);
  }
  for(const reason of ["UPLOAD_QUEUE_FULL","UPLOAD_QUEUE_TIMEOUT","UPLOAD_MEMORY_PRESSURE"]){
    const s={status:"queued",phase:"waiting_resources",wait:{reason,waited_seconds:9999,
      next_retry_at:"2026-12-27T08:30:00+08:00",extra:"private"}};
    for(const job of [ReaderTransferState(s),ReaderProgress.appendReceipt({...s,mode:"selective_append"})]){
      assert.equal(job.phase,"resource-wait");
      assert.equal(job.active,true);
      assert.doesNotMatch(JSON.stringify(job),/private/);
      assert.match(ReaderProgress.batchText(job,true),reason==="UPLOAD_MEMORY_PRESSURE"?/内存/:/排队/);
      assert.match(ReaderProgress.currentText(job,false),/automatic/i);
    }
  }
  assert.equal(ReaderTransferState({status:"processing",phase:"persisting",wait:{reason:"UPLOAD_MEMORY_PRESSURE"}}).phase,"processing");
});

function recoveryModel({lose="chunk",always=false,stopStatus,badAck=false}={}){
  const file=new Blob(["abcdef"]),binding={size:6,sha256:"a".repeat(64),project:null,excerpt:false};
  const calls=[],sent=[],steps=[],begins=[];let offset=0,accepted=false,lost=false,finishes=0,retries=0;
  const request=async(route,opts={})=>{
    calls.push(route);
    if(always)throw TypeError("Synthetic network loss");
    if(route==="requests/synthetic")return {json:async()=>({id:accepted?"received":null})};
    if(route==="transfers/synthetic"){
      begins.push(opts.body);
      if(stopStatus)throw Object.assign(Error("Synthetic rejected admission"),{status:stopStatus});
      return {json:async()=>({size:6,offset,chunk_bytes:3})};
    }
    if(route.endsWith("/chunks")){
      const at=Number(opts.body.get("offset"));sent.push(at);assert.equal(at,offset);
      offset+=opts.body.get("chunk").size;
      if(lose==="chunk"&&!lost){lost=true;throw TypeError("Synthetic lost chunk response");}
      return {json:async()=>({size:6,offset:badAck?offset-1:offset})};
    }
    if(route.endsWith("/finish")){
      finishes++;accepted=true;
      if(lose==="finish"&&!lost){lost=true;throw TypeError("Synthetic lost finish response");}
      return {json:async()=>({id:"received"})};
    }
    throw Error("Unexpected synthetic endpoint");
  };
  const run=options=>ReaderUpload({key:"synthetic",file,binding,request,report:s=>steps.push(s),
    retryLimit:2,onRetry(){retries++;},...options});
  return {run,calls,sent,steps,begins,binding,get retries(){return retries;},get finishes(){return finishes;}};
}

test("opt-in automatic lost-chunk recovery reads receipt and durable offset before sending the next bytes",async()=>{
  const m=recoveryModel();assert.equal((await m.run()).id,"received");
  assert.deepEqual(m.calls,["requests/synthetic","transfers/synthetic","transfers/synthetic/chunks",
    "requests/synthetic","transfers/synthetic","transfers/synthetic/chunks","transfers/synthetic/finish"]);
  assert.deepEqual(m.sent,[0,3]);assert.deepEqual(m.steps.map(p=>p.uploadBytes),[0,3,6]);
  assert.equal(m.retries,1);assert.equal(m.finishes,1);assert.equal(new Set(m.begins).size,1);
});

test("automatic lost-finish recovery accepts only the original receipt, without a second finish/admission",async()=>{
  const m=recoveryModel({lose:"finish"});assert.equal((await m.run()).id,"received");
  assert.equal(m.calls.at(-1),"requests/synthetic");assert.equal(m.begins.length,1);
  assert.equal(m.finishes,1);assert.equal(m.retries,1);assert.deepEqual(m.sent,[0,3]);
});

test("automatic network recovery is capped at two cycles, while the default still leaves retry to the caller",async()=>{
  const m=recoveryModel({always:true});
  await assert.rejects(m.run({retryLimit:100}),e=>e.code==="NETWORK_UNAVAILABLE");
  assert.equal(m.retries,2);assert.deepEqual(m.calls,Array(3).fill("requests/synthetic"));
  const old=recoveryModel();await assert.rejects(old.run({retryLimit:0}),/lost chunk response/);
  assert.equal(old.retries,0);assert.deepEqual(old.sent,[0]);
});

test("automatic recovery stops on auth, semantic conflict, integrity rejection and impossible acknowledgement",async()=>{
  for(const status of [401,403,409,422]){
    const m=recoveryModel({stopStatus:status});
    await assert.rejects(m.run(),e=>e.status===status);assert.equal(m.retries,0);
    assert.deepEqual(m.calls,["requests/synthetic","transfers/synthetic"]);assert.deepEqual(m.sent,[]);
  }
  const invalid=recoveryModel({lose:null,badAck:true});
  await assert.rejects(invalid.run(),e=>e.code==="UPLOAD_OFFSET_INVALID");
  assert.equal(invalid.retries,0);assert.deepEqual(invalid.sent,[0]);
});

test("automatic recovery freezes the authorized binding and abort cannot initiate another request",async()=>{
  const m=recoveryModel();
  assert.equal((await m.run({onRetry(){m.binding.project="different-target";}})).id,"received");
  assert.equal(new Set(m.begins).size,1);assert.equal(JSON.parse(m.begins[1]).project,null);
  const controller=new AbortController(),aborted=recoveryModel();
  await assert.rejects(aborted.run({signal:controller.signal,onRetry(){controller.abort();}}),e=>e.name==="AbortError");
  assert.deepEqual(aborted.calls,["requests/synthetic","transfers/synthetic","transfers/synthetic/chunks"]);
});

test("batch server counters require a measured denominator and may reset between stages",()=>{
 const p=globalThis.ReaderProgress;
 const active={phase:'processing',stats:{serverProgress:81}};
 assert.doesNotMatch(p.batchText(active,false),/%/);
 assert.equal(p.batchText({...active,serverUnits:{stage:'messages',done:4,total:7}},false),'Saving messages · 4/7');
 assert.equal(p.batchText({...active,serverUnits:{stage:'checking_sources',done:1048576,total:2097152}},true),'校验来源文件 · 1.0 MiB / 2.0 MiB');
 assert.equal(p.batchText({...active,serverUnits:{stage:'checking_draft',done:1024,total:30000}},false),'Checking messages · 1024/30000');
 assert.equal(p.batchText({...active,serverUnits:{stage:'saving_attachments',done:32,total:15000}},true),'保存附件 · 32/15000');
 assert.equal(p.batchText({...active,serverUnits:{stage:'search',done:41000}},false),'Building search index · 41000 documents indexed');
 for(const units of [{stage:'search',done:41000,total:42000},{stage:'search',done:true},{stage:'search',done:0}])assert.equal(p.serverUnits(units),null);
 for(const units of [{stage:'messages',done:8,total:7},{stage:'messages',done:0,total:0},{stage:'private',done:1,total:3}])assert.equal(p.batchText({...active,serverUnits:units},false),'Reader is processing');
});
