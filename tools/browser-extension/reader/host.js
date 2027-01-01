/* global ReaderArchive, READER_ORIGIN */
// Offscreen documents only have chrome.runtime. Ask the worker once and
// never accept an origin supplied by a panel message or a capture port.
const hostSite=globalThis.READER_SITES?chrome.runtime.sendMessage({kind:"host-rpc",op:"site"}).then(r=>{
  if(!globalThis.READER_SITES.includes(r?.value))throw Error("Reader unavailable.");
  globalThis.READER_ORIGIN=r.value;
}):null;
const rpc=async(op,fields={})=>{if(hostSite)await hostSite;const r=await chrome.runtime.sendMessage({kind:"host-rpc",op,...fields,origin:READER_ORIGIN});if(r?.error)throw Object.assign(Error(r.error),{status:r.status,code:r.code});return r?.value};
const typed=(method,payload)=>({method,headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
const uuid=s=>typeof s==="string"&&/^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i.test(s);
async function api(device,path,opts={},refreshed=false){
  const token=await rpc("access",{device});
  if(typeof token!=="string"||!token)throw Error("Reader authorization unavailable.");
  let r;
  try{r=await fetch(READER_ORIGIN+"/api/extension/v1/"+path,{...opts,...(!opts.method?{signal:globalThis.AbortSignal?.timeout(10000)}:{}),credentials:"omit",redirect:"error",cache:"no-store",
    headers:{...opts.headers,Authorization:"Bearer "+token}});}
  catch(e){if(e.name==="TypeError"||e.name==="TimeoutError")throw Object.assign(Error("Reader unavailable"),{code:"NETWORK_UNAVAILABLE"});throw e;}
  if(await rpc("device")!==device)throw Error("Reader account changed.");
  if(r.status===401&&!refreshed){
    // Refresh only the rejected token under the device lock. Never replay a write.
    const fresh=await rpc("access",{device,rejected:token});
    if(fresh!==token){
      if(!opts.method||opts.method==="GET")return api(device,path,opts,true);
      throw Object.assign(Error("Check the original request"),{code:"ACCESS_RENEWED"});
    }
  }
  if(!r.ok){const e=Error("Reader HTTP "+r.status);e.status=r.status;
    const after=r.headers.get("Retry-After");
    if(after){const at=/^\d+$/.test(after)?Date.now()+Number(after)*1000:Date.parse(after);
      if(Number.isSafeInteger(at))e.retryAt=at;}
    try{const {detail}=await r.json();e.code=ReaderProgress.diagnostic({category:"unknown",code:detail?.code})?.code;}catch{}
    throw e;}
  // Validate the actual server boundary, including requests made by the
  // resumable uploader after a lost chunk/finish response.
  if(path.startsWith("requests/")){
    const value=await r.clone().json().catch(()=>null);
    if(value?.id===null&&value.status==="canceled")throw Object.assign(Error("Cancelled by Reader"),{code:"READER_TRANSFER_CANCELED"});
    if(!value||!Object.hasOwn(value,"id")||value.id!==null&&!uuid(value.id))
      throw Object.assign(Error("Invalid request receipt"),{code:"UPLOAD_RECEIPT_INVALID"});
  }
  if(await rpc("device")!==device)throw Error("Reader account changed.");
  return r;
}
async function ledger(key,patch,owner){
  await navigator.locks.request("reader-jobs",async()=>{
    const jobs=await rpc("jobs"),job=jobs.find(j=>j.key===key);
    // A delayed progress flush cannot recreate a discarded job or cross accounts.
    if(owner&&(!job||job.device!==owner||await rpc("device")!==owner))return;
    const before=job&&JSON.stringify(job);
    patch={...patch,changedAt:ReaderProgress.stateTime(job,patch)};
    if(patch.phase&&job?.nextCheckAt&&!Object.hasOwn(patch,"nextCheckAt"))patch.nextCheckAt=null;
    if(patch.step)patch.step=ReaderProgress.snapshot(patch.step);
    const stats=ReaderProgress.accumulate(ReaderProgress.accumulate(job?.stats,patch.stats),patch.step);
    if("percent" in patch)Object.assign(stats,ReaderProgress.accumulate(stats,{serverProgress:patch.percent}));
    if(job?.stats||Object.keys(stats).length||patch.phase==="reading")patch.stats=stats;
    if("diagnostic" in patch)patch.diagnostic=ReaderProgress.diagnostic(patch.diagnostic);
    if(patch.phase&&patch.phase!=="resource-wait"&&job?.waitReason){
      patch.waitReason=null;
      patch.resourceRetryAt=null;
    }
    if(["reading","uploading"].includes(patch.phase)&&!Number.isSafeInteger(job?.startedAt))patch.startedAt=Date.now();
    // An inactive stop freezes elapsed time; resuming the same task keeps its
    // first start. A received package is still active, not a saved conversation.
    if(patch.active===true)patch.finishedAt=null;
    else if(patch.active===false)patch.finishedAt=Number.isSafeInteger(job?.finishedAt)?job.finishedAt:Date.now();
    if(job){Object.assign(job,patch);if(before===JSON.stringify(job))return;}else jobs.push({key,...patch});
    const batch=await rpc("batch");
    const keep=j=>ReaderProgress.holdsSource(j)||ReaderProgress.canRecapture(j)||uuid(j.iid)&&ReaderProgress.watchReceipt(j)||
      !!j.batch&&(j.batch===batch?.id||batch?.retained?.includes(j.batch));
    const kept=new Set(jobs.filter(keep));for(const j of jobs.filter(j=>!kept.has(j)).slice(-12))kept.add(j);
    const parents=new Set([...kept].map(j=>j.replacementOf).filter(Boolean)),keptKeys=new Set([...kept].map(j=>j.key));
    await rpc("saveJobs",{device:owner||patch.device||job?.device,jobs:jobs.filter(j=>kept.has(j)||parents.has(j.key)||keptKeys.has(j.replacedBy))});
  });
}
const root=globalThis.ReaderStaging?.root()??navigator.storage.getDirectory(),live=new Set(),downloads=new Map(),captures=new Map();
async function erase(key){if(uuid(key))await (await root).removeEntry(key,{recursive:true}).catch(()=>{});}
async function eraseUnretained(key,device){
  await navigator.locks.request("reader-local-"+key,{ifAvailable:true},async lock=>{
    if(!lock)return;
    // A local packager may have sealed its file while this cleanup waited.
    // Only the ledger read inside the same OPFS lock can authorize deletion.
    const jobs=await rpc("jobs");
    if(device!==undefined&&await rpc("device")!==device)return;
    if(live.has(key)||[...downloads.values()].some(d=>d.key===key)||
      jobs.some(j=>j.key===key&&j.packageReady&&(device===undefined||j.device===device)))return;
    await erase(key);
  });
}
const initialized=(async()=>{
  for await(const [key] of await root)if(uuid(key))await eraseUnretained(key);
})();
async function forgetDetachedDevice(){
  const current=await rpc("device");
  for(const [port,owner] of captures)if(owner()&&owner()!==current)port.disconnect();
  await initialized;
  if(globalThis.ReaderStaging)await navigator.locks.request("reader-device",async()=>{
    if(await rpc("device")===current)await ReaderStaging.forgetDetached(()=>rpc("device"));
  });
  for await(const [key] of await root){
    if(await rpc("device")!==current)return;
    if(uuid(key))await eraseUnretained(key,current);
  }
}
function displayProgress(key,device,port,initial){
  let stats=ReaderProgress.accumulate({},initial),writes=Promise.resolve(),failure,closed=false,stage;
  const store=ReaderProgress.throttle(step=>{
    writes=writes.then(async()=>{await ledger(key,{step,stats:step},device);failure=null;}).catch(e=>{failure=e;});
  },900);
  const ui=ReaderProgress.throttle(step=>{try{port?.postMessage({op:"progress",step});}catch{}store.update(step);});
  const drain=async()=>{await writes;if(failure)throw failure;};
  return {update(value){
    if(closed)return;
    const step=ReaderProgress.snapshot(value);if(!step)return;
    stage=step.stage;
    if(step.stage==="package"&&Number.isSafeInteger(step.done))step.packageBytes=step.done;
    stats=ReaderProgress.accumulate(stats,step);ui.update({...step,...stats});
  },get stage(){return stage;},get assetBytes(){return stats.assetBytes||0;},flush(){ui.flush();store.flush();return drain();},
  close(){if(!closed){ui.flush();store.flush();ui.close();store.close();closed=true;}return drain();}};
}
async function deliver(job,file,report){
  // The sealed package belongs to the host now, even if its source tab closes.
  // Persist the wait before acquiring the device slot so a host restart can
  // resume it. No guessed percentage and no second upload while this slot is held.
  report.update({stage:"upload-wait",packageBytes:file.size});
  await report.flush();
  await ledger(job.key,{phase:"upload-wait",active:true,diagnostic:null},job.device);
  return navigator.locks.request("reader-upload-"+job.device,async()=>{
    const current=(await rpc("jobs")).find(j=>j.key===job.key&&j.device===job.device);
    if(await rpc("device")!==job.device||!current?.packageReady||current.phase==="cancelled")return;
    return upload(job,file,report);
  });
}
async function upload(job,file,report){
  if(job.replacementOf){
    const own=await (await api(job.device,"requests/"+job.key)).json();
    if(!own.id){
      await validateReplacement(job);
      await ledger(job.key,{transferStarted:true},job.device);
    }
  }
  report.update({stage:"upload",packageBytes:file.size});
  await report.flush();
  await ledger(job.key,{phase:"uploading",active:true,diagnostic:null},job.device);
  const res=await ReaderUpload({key:job.key,file,binding:job.binding,request:(p,opts)=>api(job.device,p,opts),report:report.update,retryLimit:2,
    onRetry:()=>ledger(job.key,{diagnostic:{category:"network",stage:"upload",code:"NETWORK_UNAVAILABLE",recovery:"retry_existing"}},job.device)});
  if(!uuid(res.id))throw Object.assign(Error("Unconfirmed upload receipt"),{code:"UPLOAD_RECEIPT_UNCONFIRMED"});
  await report.flush();
  if(await rpc("device")!==job.device)return;
  await ledger(job.key,{iid:res.id,packageReady:false,binding:null,stats:{uploadBytes:file.size},diagnostic:null,
    phase:job.mode==="append"?"append-ready":"received",active:job.mode!=="append",
    ...(job.mode==="append"?{settledAt:Date.now()}:{})},job.device);
  if(await rpc("device")!==job.device)return;
  await erase(job.key);
}
async function validateReplacement(job){
  const parent=(await rpc("jobs")).find(j=>j.key===job.replacementOf&&j.device===job.device);
  const changed=()=>Object.assign(Error("Recovery changed"),{code:"SOURCE_CHANGED"});
  const target=job.binding||job.intent;
  if(!parent||parent.replacedBy!==job.key||!uuid(parent.iid)||!parent.intent||!job.sourceRef||!target||
    parent.sourceKey!==await ReaderProgress.sourceKey(job.sourceRef)||parent.intent.project!==target.project||target.excerpt||job.mode==="append")throw changed();
  const receipt=await (await api(job.device,"imports/"+parent.iid)).json();
  if(receipt.id!==parent.iid||ReaderProgress.recoveryAction(receipt)!=="recapture"){
    const error=changed(),state=receipt.id===parent.iid&&ReaderTransferState(receipt);
    if(["done","cancelled","result-unavailable"].includes(state?.phase))error.original=state;
    throw error;
  }
  const binding=await (await api(job.device,"sources/status",typed("POST",{source_id:job.sourceRef}))).json();
  if(binding?.conversation_id!==parent.intent.existing)throw changed();
  if(parent.intent.project&&!(await (await api(job.device,"projects")).json()).some(p=>p.id===parent.intent.project&&!p.default))throw changed();
}
async function cancelledTransfer(job){
  await ledger(job.key,{phase:"cancelled",active:false,packageReady:false,binding:null,nextCheckAt:null,review:null,
    receiptIssue:null,recoveryAction:null,diagnostic:null},job.device);
  if(await rpc("device")===job.device)await erase(job.key);
}
async function stopDelivery(job,e){
  if(e.code==="READER_TRANSFER_CANCELED")return cancelledTransfer(job);
  if(e.code==="SOURCE_CHANGED"&&job.replacementOf&&!job.transferStarted){
    // Our own null receipt was checked before validation; begin was never sent.
    if(e.original)await ledger(job.replacementOf,{...e.original,replacedBy:null,recaptureUsed:true,receiptIssue:null,recoveryAction:null},job.device);
    await ledger(job.key,{phase:e.original?"superseded":"capture-interrupted",packageReady:false,binding:null,active:false,
      ...(e.original?{useOriginal:job.replacementOf,diagnostic:null}:{diagnostic:{category:"source",stage:"source",code:"SOURCE_BRANCH_UNVERIFIED"}})},job.device);
    if(await rpc("device")===job.device)await erase(job.key);
    return;
  }
  await ledger(job.key,{phase:e.name==="NotFoundError"?"capture-interrupted":uploadFailure(e),active:false,diagnostic:failureDiagnostic(e,"upload"),
    ...nextCheck(job,e),...(e.name==="NotFoundError"?{packageReady:false,binding:null}:{})},job.device);
}
function uploadFailure(e){
  if(e.code==="SOURCE_CHANGED")return "source-changed";
  if(e.status===413)return "instance-limit";
  if(e.status===507)return "server-storage";
  if(e.status===401)return "reconnect";
  if(e.status===403)return "access-denied";
  if(e.code==="READER_TRANSFER_PENDING")return "other-transfer";
  if(e.status===422||e.status===404)return "upload-rejected";
  return "upload-paused";
}
function failureDiagnostic(e,stage){
  if(e.name==="QuotaExceededError")return ReaderProgress.diagnostic({category:"local-storage",stage,code:"LOCAL_STORAGE_FULL",recovery:"free_storage"});
  if(e.code==="STAGING_FOLDER_UNAVAILABLE")return ReaderProgress.sourceDiagnostic(e,stage);
  if(e.code==="SOURCE_BRANCH_UNVERIFIED")return ReaderProgress.sourceDiagnostic(e,stage);
  const category=e.name==="AbortError"?"cancelled":
    e.code==="NETWORK_UNAVAILABLE"?"network":e.status===401?"auth":e.status===403?"permission":
    e.status===413?"limit":e.status===507?"server-storage":e.status===409?"conflict":
    e.status===404||e.name==="NotFoundError"?"unavailable":
    e.status===422||["UPLOAD_RECEIPT_INVALID","UPLOAD_OFFSET_INVALID","UPLOAD_RECEIPT_UNCONFIRMED"].includes(e.code)?"protocol":
    e.status>=500||e.status===429?"server":"unknown";
  return ReaderProgress.diagnostic({category,stage,status:e.status,code:e.code});
}
// These durable attempts are for an already authorized handoff. The existing
// upload protocol reconciles its key/offset on every attempt. A content review,
// invalid receipt, ownership change or user cancellation never starts a retry.
const checkDelays=[5000,30000];
function nextCheck(job,error){
  const used=job.autoChecks??0;
  if(!Number.isInteger(used)||used<0||used>=checkDelays.length)return {nextCheckAt:null};
  if(error?.code&&error.code!=="NETWORK_UNAVAILABLE")return {nextCheckAt:null};
  if(error&&(error.status!=null?![408,429,500,502,503,504].includes(error.status):error.code!=="NETWORK_UNAVAILABLE"))return {nextCheckAt:null};
  return {nextCheckAt:Math.max(Date.now()+checkDelays[used],error?.retryAt||0)};
}
// Called only while the per-item OPFS/operation lock is held.
async function advance(job,decision,resume=false,retry=false,observe=false,manual=false){
  const record=patch=>ledger(job.key,{...patch,receiptIssue:null},job.device);
  try{
    if(await rpc("device")!==job.device)return;
    if(job.packageReady){
      const previous=await (await api(job.device,"requests/"+job.key)).json();
      if(!previous||!Object.hasOwn(previous,"id")||previous.id!==null&&!uuid(previous.id))throw Object.assign(Error("Invalid receipt"),{code:"UPLOAD_RECEIPT_INVALID"});
      if(await rpc("device")!==job.device)return;
      if(uuid(previous.id)){await record({iid:previous.id,packageReady:false,binding:null,
        stats:{uploadBytes:job.binding?.size},diagnostic:null,active:job.mode!=="append",
        phase:job.mode==="append"?"append-ready":"received",...(observe?{reviewOnly:true}:{})});if(await rpc("device")===job.device)await erase(job.key);
        if(!observe)return;
        job={...job,iid:previous.id,packageReady:false};
      }else{
        if(observe){
          if(["reconnect","check","upload-unknown"].includes(job.phase))await record({phase:"upload-paused",active:false});
          else if(job.receiptIssue)await record({});
          return;
        }
        if(!resume&&job.phase!=="upload-wait"){await record({phase:"upload-paused",active:false,...(job.active&&job.phase==="uploading"?nextCheck(job):{})});return;}
        const report=displayProgress(job.key,job.device,null,job.stats);
        try{await initialized;const dir=await (await root).getDirectoryHandle(job.key,{device:job.device});
          const file=await (await dir.getFileHandle("import.zip")).getFile();
          await deliver(job,file,report);}
        catch(e){try{await report.close();}catch(problem){e=problem;}await stopDelivery(job,e);}
        finally{await report.close().catch(()=>{});}
        return;
      }
    }
    if(job.phase==="reading"&&!live.has(job.key)){
      await record({phase:"capture-interrupted",active:false,
        diagnostic:job.diagnostic||{category:"source",stage:ReaderProgress.snapshot(job.step)?.stage||"source",code:"CAPTURE_INTERRUPTED"}});return;
    }
    if(job.phase==="source-starting"&&!job.packageReady&&!job.iid){
      if((job.replacementOf||job.ticketIssuedAt)&&Date.now()-(job.ticketIssuedAt||job.startedAt)>35000)await record({phase:"capture-interrupted",active:false});
      return;
    }
    let iid=job.iid;
    if(!iid){
      const result=await (await api(job.device,"requests/"+job.key)).json();
      if(!result||!Object.hasOwn(result,"id")||result.id!==null&&!uuid(result.id))throw Object.assign(Error("Invalid receipt"),{code:"UPLOAD_RECEIPT_INVALID"});
      iid=result.id;
      if(iid==null){if(!observe)await record({phase:"upload-unknown",active:false,...nextCheck(job)});
        else if(job.receiptIssue||job.phase==="reconnect")await record({phase:"upload-unknown",active:false});return;}
      if(!uuid(iid))throw Object.assign(Error("Invalid receipt"),{code:"UPLOAD_RECEIPT_INVALID"});
      await record({iid});
    }
    let s=await (await api(job.device,"imports/"+iid)).json();
    if(await rpc("device")!==job.device)return;
    if(!s||typeof s.status!=="string"||s.id!==undefined&&s.id!==iid)throw Object.assign(Error("Invalid receipt"),{code:"UPLOAD_RECEIPT_INVALID"});
    let refused=false;
    const recovery=ReaderProgress.recoveryAction(s);
    if(retry&&!observe&&job.mode!=="append"&&(manual||!ReaderProgress.storageBlocked(ReaderProgress.failure(s.failure)))&&
       (recovery==="retry"||manual&&recovery==="manual-resume")){
      const caps=await (await api(job.device,"capabilities")).json();
      if(caps.import_retry){
        try{await api(job.device,"imports/"+iid+"/retry",typed("POST",{}));}
        catch(e){if(e.status!==409)throw e;refused=e.code!=="TASK_EXECUTION_STOPPING";}
        s=await (await api(job.device,"imports/"+iid)).json();
        if(!s||typeof s.status!=="string"||s.id!==undefined&&s.id!==iid)throw Error("Invalid receipt");
      }else refused=true;
    }
    if(job.mode==="append"||s.mode==="selective_append"){
      // A device only delivers an excerpt. It can never confirm the destination,
      // consent to a live share, or invoke the ordinary full-import commit.
      if(job.mode!=="append"||s.mode!=="selective_append"||!uuid(iid))throw Error("Source receipt mismatch");
      await record({iid,...ReaderProgress.appendReceipt(s),review:null,recoveryAction:null});return;
    }
    if(s.review){
      if(typeof s.review.receipt!=="string"||!s.review.receipt||!["new","append","unchanged","conflict"].includes(s.review.action))
        throw Object.assign(Error("Invalid preview"),{code:"UPLOAD_RECEIPT_INVALID"});
      let preview=s.review;const a=job.approval;
      const choice=job.targetChoice,target=choice||a?.recoverTarget;
      const authorized=choice?choice.receipt===preview.receipt:ReaderProgress.reviewPolicy(job,preview).bound;
      if(!observe&&authorized&&preview.action==="conflict"&&["other_source_record","update_target_changed"].includes(preview.reason)&&
        target&&preview.targets?.some(t=>t.id===target.id&&t.proof===target.proof)){
        try{
          const selected=await (await api(job.device,`imports/${iid}/target`,typed("POST",{target:target.id,proof:target.proof}))).json();
          preview=s.review=selected.review;
        }catch(e){if(e.status!==409)throw e;job.approval=a?{...a,recoverTarget:null}:null;job.targetChoice=null;
          await record({approval:job.approval,targetChoice:null});}
      }
      if(target&&preview.recovered_target&&preview.conversation_id===target.id&&preview.target_proof===target.proof){
        job.approval=a?{...a,existing:target.id,recoverTarget:null}:null;
        if(choice)job.approvedReview=(!preview.partial||choice.accept_partial)&&(!preview.live_share||choice.accept_share)?
          {receipt:preview.receipt,accept_partial:!!choice.accept_partial,accept_share:!!choice.accept_share}:null;
        job.targetChoice=null;
        await record({approval:job.approval,targetChoice:null,...(choice?{approvedReview:job.approvedReview}:{})});
      }
      // The click can authorize an in-place update even when source lookup was
      // briefly unavailable. Resolve the live original, never acquire a cleared
      // generation after the click (deletion in the intervening time wins).
      if(a?.lookupPending&&ReaderProgress.reviewPolicy(job,preview).bound&&["new","append","unchanged"].includes(preview.action)&&
        /^[\w-]{1,128}$/.test(a.sourceRef||"")&&await ReaderProgress.sourceKey(a.sourceRef)===a.sourceKey){
        const found=await (await api(job.device,"sources/status",typed("POST",{source_id:a.sourceRef}))).json();
        if(!found||!Object.hasOwn(found,"conversation_id")||found.conversation_id!==null&&!uuid(found.conversation_id))
          throw Object.assign(Error("Invalid source receipt"),{code:"UPLOAD_RECEIPT_INVALID"});
        if(found.conversation_id!==(preview.action==="new"?null:preview.conversation_id)){
          await record({phase:"check",active:false,review:null,...nextCheck(job)});return;
        }
        const {lookupPending,sourceRef,...fixed}=a;
        job.approval={...fixed,existing:found.conversation_id,rebind:null};
        await record({approval:job.approval});
      }
      const policy=ReaderProgress.reviewPolicy(job,preview);
      const saved=job.approvedReview?.receipt===s.review.receipt?job.approvedReview:null;
      const allowed=job.blockedReceipt!==s.review.receipt&&!job.skipApproval&&(!job.approval||policy.bound)&&(policy.clean||saved);
      if(observe&&allowed){
        // Observation never calls commit, even if the last POST reply was lost.
        // Wake a separate, locked pass using the original durable decision.
        await record({phase:"received",active:true,review:null,diagnostic:null});return;
      }
      if(job.approval&&!policy.bound)decision=null;
      if(!decision&&allowed&&(!job.approval||policy.bound))decision=saved||policy.decision;
      if(observe||!decision&&(job.approval||job.skipApproval||retry||job.reviewOnly||["review","attention","reconnect","check"].includes(job.phase)||s.review.partial||s.review.live_share||s.review.action==="conflict")){
        await record({phase:"review",active:false,review:s.review,diagnostic:null,
          ...(s.review.partial||s.review.live_share||s.review.action==="conflict"?{contentDecision:true}:{})});return;
      }
      if(decision&&decision.receipt!==s.review.receipt){await record({phase:"review",active:false,review:s.review,diagnostic:null});return;}
      if(job.replacementOf&&!decision){
        // The parent can be cancelled or commit while the replacement is uploading/analysing.
        // An accepted replacement is retained for an explicit decision, never silently committed or deleted.
        try{await validateReplacement(job);}catch{
          await record({phase:"review",active:false,reviewOnly:true,recoveryReview:true,review:s.review,diagnostic:null});return;
        }
      }
      const send=decision||{receipt:s.review.receipt};
      // Persist a manual compound choice before sending. A later poll must
      // inspect the server first and may only reuse that exact review receipt.
      if(decision&&(decision.accept_partial||decision.accept_share||decision.separate))await record({approvedReview:decision,blockedReceipt:null});
      try{await api(job.device,`imports/${iid}/commit`,typed("POST",send));}
      catch(e){if(e.status!==409)throw e;
        await record({phase:"check",active:false,review:null,approvedReview:null,blockedReceipt:s.review.receipt,...nextCheck(job)});return;}
      await record({phase:"queued",active:true,review:null,reviewOnly:false,approvedReview:null,blockedReceipt:null,recoveryReview:false,diagnostic:null,
        scopeComplete:policy.expectedOmission===true});return;
    }
    const state=ReaderTransferState(s);
    if(state.phase==="done"&&job.phase==="done")state.settledAt=job.settledAt;
    const action=s.id===iid?ReaderProgress.recoveryAction(s):null;
    await record({...state,...(state.active||["done","cancelled","result-unavailable"].includes(state.phase)?{review:null}:{}),
      ...(["done","cancelled","result-unavailable"].includes(state.phase)?{approval:null,approvedReview:null,targetChoice:null}:{}),
      recoveryAction:action==="retry"&&(refused||job.retryRefused)?null:action,retryRefused:refused||!!job.retryRefused,
      ...(observe&&state.active&&!job.active?{reviewOnly:true}:{})});
  }catch(e){if(e.code==="READER_TRANSFER_CANCELED")return cancelledTransfer(job);
    if(observe){await ledger(job.key,{receiptIssue:failureDiagnostic(e,"server")},job.device);return;}
    await record({phase:e.status===401?"reconnect":e.status===403?"access-denied":"check",active:false,
    diagnostic:failureDiagnostic(e,job.packageReady?"upload":"server"),...nextCheck(job,e)});}
}
async function progress(snapshot,decision,resume=false,retry=false,background=false,observe=false){
  await initialized;
  return navigator.locks.request("reader-local-"+snapshot.key,{ifAvailable:background},async lock=>{
    if(!lock||await rpc("device")!==snapshot.device)return;
    const job=(await rpc("jobs")).find(j=>j.key===snapshot.key&&j.device===snapshot.device);
    if(!job||job.phase==="cancelled"||live.has(job.key)||observe&&job.phase==="reading")return;
    if(background&&!observe&&!job.active&&job.phase==="attention"&&retry){
      if(job.recoveryAction!=="retry"||job.retryAttempted||job.replacedBy||job.receiptIssue)return;
      // Reserve before the POST, including when the host dies after the server accepted it.
      await ledger(job.key,{retryAttempted:true,reviewOnly:true},job.device);job.reviewOnly=true;
    }else if(background&&!observe&&!job.active&&job.phase!=="other-transfer"){
      if(!ReaderProgress.scheduledCheck(job)||job.nextCheckAt>Date.now())return;
      const used=job.autoChecks??0;
      if(!Number.isInteger(used)||used<0||used>=checkDelays.length){await ledger(job.key,{nextCheckAt:null},job.device);return;}
      job.autoChecks=used+1;
      // Reserve the attempt inside the per-item lock before any network I/O.
      // On host restart the next bounded attempt can still pick up a lost reply.
      await ledger(job.key,{autoChecks:job.autoChecks,...nextCheck(job)},job.device);
      resume=!!job.packageReady;
    }
    return advance(job,decision,resume,retry,observe,!background);
  });
}
const observedAt=new Map(),observations=new Map();
async function observeJob(job,force=false){
  if(observations.has(job.key))return observations.get(job.key);
  if(!force&&Date.now()-(observedAt.get(job.key)||0)<30000)return;
  observedAt.set(job.key,Date.now());
  const task=progress(job,undefined,false,false,false,true);
  observations.set(job.key,task);
  try{await task;}finally{observations.delete(job.key);}
}
let nextTransferCheck=0;
async function tick(){
  const jobs=await rpc("jobs");
  for(const key of observedAt.keys())if(!jobs.some(j=>j.key===key))observedAt.delete(key);
  for(const j of jobs)if(!live.has(j.key)){
    if(j.active||ReaderProgress.scheduledCheck(j)&&j.nextCheckAt<=Date.now()){
      observedAt.set(j.key,Date.now());await progress(j,undefined,false,false,true);
    }
    else if(j.phase==="attention"&&j.recoveryAction==="retry"&&!j.retryAttempted&&!j.receiptIssue&&
            !ReaderProgress.storageBlocked(j.diagnostic)){
      observedAt.set(j.key,Date.now());await progress(j,undefined,false,true,true);
    }
    else if(j.phase==="source-starting"&&(j.replacementOf||j.ticketIssuedAt)&&Date.now()-(j.ticketIssuedAt||j.startedAt)>35000)await progress(j,undefined,false,false,false,true);
  }
  const queued=jobs.find(j=>j.phase==="other-transfer"&&j.packageReady);
  if(queued&&Date.now()>=nextTransferCheck){nextTransferCheck=Date.now()+30000;await progress(queued,undefined,true,false,true);}
  // Cold history must not put a slow, stopped receipt ahead of a new active import.
  // Only a few background reads at once; explicit source/task reads can go straight to their key.
  const now=Date.now(),slots=Math.max(0,3-observations.size);
  const cold=jobs.filter(j=>!live.has(j.key)&&ReaderProgress.watchReceipt(j)&&!ReaderProgress.scheduledCheck(j)&&
    !observations.has(j.key)&&now-(observedAt.get(j.key)||0)>=30000)
    .sort((a,b)=>(observedAt.get(a.key)||0)-(observedAt.get(b.key)||0));
  await Promise.all(cold.slice(0,slots).map(j=>observeJob(j)));
}
setInterval(()=>tick().catch(()=>{}),2500);
chrome.runtime.onConnect.addListener(port=>{
  if(!port.name.startsWith("reader:")||!uuid(port.name.slice(7)))return;
  const sender=port.sender,u=new URL(sender.url);
  if(!sender.tab||sender.frameId!==0||u.origin!=="https://chatgpt.com")return;
  let key=crypto.randomUUID(),t,dir,archive,current,assetPath,meta,count=0,finished=false,working=false,closed=false,report,writing=false;
  let staticAbort,pendingStatic=null,staticInput=null;
  captures.set(port,()=>t?.device);
  const assets=new Map(),assetOwners=new Map(),usedAssets=new Set();let lastSelectedUser=null,delivered=false,sourceStop,stopped,cleanup;
  // Disconnect, message failure and finally can all retire the same port.
  // A retry may already own this key by the time the last handler runs.
  const clean=(reason,error)=>cleanup??=retire(reason,error).finally(()=>live.delete(key));
  async function retire(reason,error){
    staticAbort?.abort();
    staticInput=null;
    try{await report?.close();}catch(problem){error||=problem;}
    await Promise.allSettled([archive,current].filter(Boolean).map(w=>w.abort()));
    // A refused directory lookup never granted this port ownership.
    if(dir&&(!delivered||await rpc("device")!==t.device))await erase(key);
    if(t&&!delivered&&await rpc("device")===t.device){
      const diag=reason==="quota"?failureDiagnostic(error,report?.stage||"source"):sourceStop||
        (error?failureDiagnostic(error,report?.stage||"source"):{category:reason==="cancel"?"cancelled":"source",stage:report?.stage||"source",
          code:reason==="cancel"?"CAPTURE_CANCELLED":"CAPTURE_INTERRUPTED"});
      await ledger(key,{device:t.device,phase:diag.category==="cancelled"?"cancelled":reason==="quota"?"storage-full":"capture-interrupted",active:false,
        diagnostic:diag},t.device);
    }
  }
  const finishStop=()=>stopped||=(async()=>{finished=true;await clean();try{port.postMessage({op:"source-stopped"});}catch{}})();
  port.onDisconnect.addListener(()=>{closed=true;staticAbort?.abort();captures.delete(port);if(!working&&!finished)void (sourceStop?finishStop():clean()).catch(()=>{});});
  port.onMessage.addListener(async m=>{
    if(m.op==="observe"){if(report&&!delivered&&!closed)report.update(m.step);return;}
    if(m.op==="source-stop"){
      if(closed&&!sourceStop)return; // Do not replace a host-originated terminal failure.
      if(finished||delivered){try{port.postMessage({op:"source-stopped"});}catch{}return;}
      if(!t&&!working)return;
      sourceStop??=ReaderProgress.sourceDiagnostic(m.diagnostic,report?.stage||"source");closed=true;staticAbort?.abort();
      if(!working)await finishStop();return;
    }
    if(closed)return;
    if(working||finished){port.disconnect();return;}working=true;
    let response;
    try{
      if(staticInput&&!["static-data","static"].includes(m.op))throw Error("Incomplete static input");
      if(!t){
        if(m.op!=="hello")throw Error("Capture not authorized.");
        const ticket=await rpc("ticket",{ticket:port.name.slice(7),tab:sender.tab.id,doc:sender.documentId});
        if(!uuid(ticket.attempt)||!ticket.sourceKey||live.has(ticket.attempt))throw Error("Capture expired.");
        if(ticket.batch){
          // A retry can reuse an idempotency key. Never recapture a sealed
          // archive if a different view handed off while the ticket travelled.
          const job=(await rpc("jobs")).find(j=>j.key===ticket.attempt);
          if(!job||job.device!==ticket.device||job.batch!==ticket.batch||job.sourceKey!==ticket.sourceKey||
            job.iid||job.packageReady||job.phase!=="source-starting"||live.has(ticket.attempt))throw Error("Capture expired.");
        }
        t=ticket;
        key=t.attempt;live.add(key);await ledger(key,{device:t.device,sourceKey:t.sourceKey,mode:t.mode==="append"?"append":"save",phase:"reading",active:true,diagnostic:null,...(t.batch?{batch:t.batch}:{}),
          ...(!t.batch&&/^\/(?:g\/[\w-]+\/)?c\/[\w-]{1,128}\/?$/.test(t.path)?{sourcePath:t.path}:{}),
          ...(t.replacementOf?{replacementOf:t.replacementOf}:{})});
        await initialized;dir=await (await root).getDirectoryHandle(key,{create:true,device:t.device,fresh:!!t.batch});
        report=displayProgress(key,t.device,port);report.update({stage:"source",pages:1});
      }else if(m.op==="verify-source"&&t.expected&&!delivered){
        if(t.expected.scope!==m.scope)throw Object.assign(Error("Source changed"),{code:"SOURCE_BRANCH_UNVERIFIED"});
      }else if(m.op==="cancel-selection"&&t.mode==="append"&&!meta&&!count&&!delivered){finished=true;await clean("cancel");
      }else if(m.op==="header"&&!meta&&(t.sourceId||t.path.replace(/\/$/,"").split("/").at(-1))===m.id&&["tree","list"].includes(m.lineage)){
        if(t.mode==="append"&&m.lineage!=="list")throw Error("Sparse content is not a complete branch");
        if(t.expected&&(t.expected.scope!==m.scope||t.expected.branch!==m.branch||m.lineage!=="tree"))
          throw Object.assign(Error("Source changed"),{code:"SOURCE_BRANCH_UNVERIFIED"});
        const approval=ReaderProgress.captureApproval(t,m);
        if(approval)await ledger(key,{approval},t.device);
        if(t.mode!=="append"&&m.lineage==="tree"&&/^[a-f0-9]{64}$/.test(m.scope)&&/^[a-f0-9]{64}$/.test(m.branch)&&
          !!t.user&&typeof t.textOnly==="boolean"&&(t.existing===null||uuid(t.existing))&&(t.project===null||uuid(t.project))){
          await ledger(key,{intent:{version:1,scope:m.scope,branch:m.branch,user:t.user,textOnly:t.textOnly,project:t.project,existing:t.existing},
            ...(ReaderProgress.sourceSnapshotValid(m.snapshot)&&m.snapshot.scope===m.scope?{sourceSnapshot:m.snapshot}:{})},t.device);
        }
        meta={id:m.id,title:String(m.title).slice(0,512),lineage:m.lineage,excerpt:t.mode==="append"};
        archive=await ReaderArchive.writer(dir,meta);
      }else if(m.op==="card-image"&&meta&&!current&&!writing&&!pendingStatic&&!staticInput&&t.textOnly!==true&&typeof m.id==="string"&&/^[\w-]{1,128}$/.test(m.id)){
        // The original ZIP uses its background context for this CORS-only image
        // host. Restrict it to an authorized capture, no credentials/redirects,
        // and stream into this attempt's OPFS rather than a generic fetch RPC.
        const url=new URL(m.url);
        if(url.origin!=="https://images.openai.com"||url.username||url.password||url.hash)throw Error("Unsupported card image");
        staticAbort??=new AbortController();staticAbort.signal.throwIfAborted();
        const net=new AbortController(),cancel=()=>net.abort();let timer;
        const deadline=()=>{clearTimeout(timer);timer=setTimeout(()=>net.abort(),15000);};
        staticAbort.signal.addEventListener("abort",cancel,{once:true});deadline();
        try{let file;
        try{file=await fetch(url.href,{credentials:"omit",cache:"no-store",redirect:"error",referrerPolicy:"no-referrer",signal:net.signal});}
        catch{staticAbort.signal.throwIfAborted();}
        const mime=file?.headers?.get("Content-Type")?.split(";")[0].trim().toLowerCase();
        if(!file?.ok||!file.body||/^(?:text\/html|application\/(?:json|xhtml))/.test(mime)){await file?.body?.cancel().catch(()=>{});response={image:{missing:true}};}
        else{
          const digest=new ReaderSHA256();digest.update(new TextEncoder().encode(m.id+":"+url.href));
          const head=new Uint8Array(1024);
          const handle=archive.stage(),w=await handle.createWritable(),reader=file.body.getReader(),before=report.assetBytes;let bytes=0,failed=false;
          try{
            for(;;){let chunk;
              try{chunk=await reader.read();}catch{staticAbort.signal.throwIfAborted();failed=true;break;}
              if(chunk.done)break;deadline();
              if(bytes<head.length)head.set(chunk.value.subarray(0,head.length-bytes),bytes);
              await w.write(chunk.value);bytes+=chunk.value.length;
              report.update({stage:"asset",done:bytes,assetBytes:before+bytes});staticAbort.signal.throwIfAborted();
            }
            const size=file.headers.get("Content-Encoding")?null:file.headers.get("Content-Length");
            const ext=pictureType(head.subarray(0,Math.min(bytes,head.length)),mime);
            if(!ext||!bytes||size!==null&&Number(size)!==bytes)failed=true;
            if(failed){await w.abort();response={image:{missing:true,bytes}};}
            else{
              const path="assets/"+digest.hex().slice(0,20)+"-ui-image."+ext;
              if(assets.has(path))throw Error("Duplicate card image");
              await w.close();assets.set(path,handle);assetOwners.set(path,m.id);response={image:{path,bytes}};
            }
          }catch(e){await w.abort().catch(()=>{});throw e;}
          finally{await reader.cancel().catch(()=>{});reader.releaseLock();}
        }
        }finally{clearTimeout(timer);staticAbort.signal.removeEventListener("abort",cancel);}
      }else if(m.op==="static-open"&&meta&&!current&&!writing&&!pendingStatic&&!staticInput&&typeof m.id==="string"&&/^[\w-]{1,128}$/.test(m.id)){
        staticInput={id:m.id,parts:[]};
      }else if(m.op==="static-data"&&staticInput&&typeof m.value==="string"&&m.value.length<=65536){
        staticInput.parts.push(m.value);
      }else if(m.op==="static"&&staticInput){
        // This capability is available only on the already authorized source
        // port, after a verified header. There is no web-page render RPC.
        // Input stays in memory only and is never an archive/OPFS member.
        const id=staticInput.id,input=JSON.parse(staticInput.parts.join(""));staticInput=null;
        if(!input.dil||typeof input.dil!=="object")throw Error("Invalid static input");
        const pictures=input.pictures||[];
        if(!Array.isArray(pictures)||pictures.some(p=>!Array.isArray(p)||p.length!==2||typeof p[0]!=="string"||!assets.has(p[1])||assetOwners.get(p[1])!==id))throw Error("Unbound card image");
        staticAbort??=new AbortController();
        const value=await ReaderStatic.capture({id,dil:input.dil,contentReferences:input.contentReferences},{
          textOnly:t.textOnly===true,signal:staticAbort.signal,progress:report.update,pictures,readImage:path=>assets.get(path).getFile(),store:async(path,bytes)=>{
            if(assets.has(path))throw Error("Duplicate static asset");
            const handle=archive.stage(),w=await handle.createWritable();
            try{await w.write(bytes);await w.close();}catch(e){await w.abort().catch(()=>{});throw e;}
            assets.set(path,handle);
          }});
        staticAbort.signal.throwIfAborted();pendingStatic={id,assets:[...value.assets,...pictures.map(p=>p[1])]};
        // Recovered prose can be longer than the fallback or compiled program.
        // Keep the return direction bounded too, without truncating the text.
        for(let pos=0;pos<value.body.length;){
          staticAbort.signal.throwIfAborted();let end=Math.min(value.body.length,pos+65536);
          if(end<value.body.length&&/[\ud800-\udbff]/.test(value.body[end-1]))end--;
          port.postMessage({op:"static-text",value:value.body.slice(pos,end)});pos=end;
        }
        const {body,...metadata}=value;response={static:metadata};
      }else if(m.op==="asset"&&meta&&!current&&!writing&&typeof m.path==="string"&&/^assets\/[\p{L}\p{N}_.-]{1,200}$/u.test(m.path)&&!assets.has(m.path)){
        assetPath=m.path;const handle=archive.stage();assets.set(assetPath,handle);current=await handle.createWritable();
        if(typeof m.id==="string")assetOwners.set(assetPath,m.id);
      }else if(m.op==="chunk"&&current&&typeof m.data==="string"&&m.data.length<=262144){
        const data=Uint8Array.from(atob(m.data),x=>x.charCodeAt(0));
        await current.write(data);
      }else if(m.op==="dropAsset"&&current){await current.abort();current=null;
        assets.delete(assetPath);assetOwners.delete(assetPath);
      }else if(m.op==="endAsset"&&current){await current.close();current=null;
      }else if(m.op==="message-start"&&meta&&!current&&!writing){
        const row=m.row;if(!row||!Array.isArray(row.assets)||row.assets.some(p=>!assets.has(p)))throw Error("Invalid source message");
        if(pendingStatic&&(pendingStatic.id!==row.id||pendingStatic.assets.some(p=>!row.assets.includes(p))))throw Error("Unbound static preview");
        // Only the worker's one-use capability-bound ticket enables the range
        // contract. Never accept this permission from a source-page message.
        if(t.mode==="append"&&t.extendedSelection!==true&&count>=250)throw Error("Select up to 250 messages for one reviewed append.");
        if(t.mode==="append"){
          if(row.sourcePath||!["user","assistant"].includes(row.role)||row.question!=null&&
            (row.role!=="assistant"||row.question!==lastSelectedUser))throw Error("Unselected source relationship");
          if(row.role==="user")lastSelectedUser=row.id;
          for(const path of row.assets)usedAssets.add(path);
        }
        await archive.begin(row);writing=true;pendingStatic=null;
      }else if(m.op==="text"&&writing&&typeof m.value==="string"&&m.value.length<=65536){await archive.text(m.value);
      }else if(m.op==="message-end"&&writing){await archive.end();writing=false;count++;
      }else if(m.op==="finish"&&meta&&count&&!current&&!writing&&!pendingStatic){
        if(!Array.isArray(m.images)||m.images.some(p=>!assets.has(p)))throw Error("Invalid image reference");
        if(t.mode==="append"&&usedAssets.size!==assets.size)throw Error("Only selected resources can be sent");
        meta.partial=!!m.partial;meta.images=m.images;report.update({stage:"package",done:0});
        const zip=await archive.finish(assets,report.update,()=>{
          if(closed)throw Error("Source closed before package handoff.");
        });archive=null;
        if(closed||await rpc("device")!==t.device||!t.batch&&!await rpc("source-current",{tab:t.tab,doc:t.doc,path:t.path}))throw Error("Source tab or account changed.");
        for await(const [name] of dir)if(name!=="import.zip")await dir.removeEntry(name);
        if(closed)throw Error("Source closed before package handoff.");
        const job={key,mode:t.mode,device:t.device,...(t.replacementOf?{replacementOf:t.replacementOf,sourceRef:meta.id}:{}),
          binding:{size:zip.size,sha256:meta.zipDigest,project:t.project||null,excerpt:t.mode==="append"}};
        const c=m.coverage,coverage=c?.version===1&&Number.isSafeInteger(c.files)&&c.files>=0&&typeof c.unidentified==="boolean"?
          {version:1,files:c.files,unidentified:c.unidentified}:null;
        await ledger(key,{...job,phase:"upload-wait",active:true,partial:meta.partial,losses:m.losses,coverage,packageReady:true});delivered=true;
        try{
          await deliver(job,zip,report);
        }catch(e){try{await report.close();}catch(problem){e=problem;}
          await stopDelivery(job,e);throw e;}
        await report.close();finished=true;live.delete(key);
      }else throw Error("Invalid transfer sequence");
      if(!closed)port.postMessage({ok:true,...response});
    }catch(e){
      const quota=e.name==="QuotaExceededError",zh=navigator.language?.startsWith("zh");
      const message=quota?(zh?"本机暂存空间不足。请在插件设置中更改导入暂存位置后重试。":"Local staging is full. Change the import staging location in extension settings and retry."):
        e.code==="STAGING_FOLDER_UNAVAILABLE"?(delivered?
          (zh?"上传包仍在原文件夹。请在插件设置中重新授权该文件夹后续传。":"Restore access to the original staging folder in extension settings to resume the upload."):
          (zh?"暂存文件夹不可用。请重新授权，或在插件设置中更换暂存位置后重新读取。":"Restore access or change the staging location in extension settings and read the source again.")):e.message;
      if(!closed)port.postMessage({error:message});
      closed=true;await clean(quota?"quota":null,e);port.disconnect();
    }
    finally{working=false;if(sourceStop)await finishStop();else if(closed&&!finished)await clean();}
  });
});
chrome.runtime.onMessage.addListener((m,s,reply)=>{
  if(hostSite&&["reader-observe","reader-resume","panel-host"].includes(m.kind)){
    hostSite.then(()=>{if(!handleHostMessage(m,s,reply)&&m.origin===READER_ORIGIN)reply({error:"Unavailable"});},
      ()=>reply({error:"Reader unavailable."}));
    return true;
  }
  return handleHostMessage(m,s,reply);
});
// Look only at a bounded prefix. The original object is never decoded into
// a canvas here, so an animated GIF or vector remains the source file.
function pictureType(head,mime){
  const prefix=new TextDecoder().decode(head).trimStart();
  if(/^<(?:!doctype\s+html|html|head|body|script)\b|^[{\[]/i.test(prefix))return null;
  if(/^(?:<\?xml[^>]*>\s*)?(?:<!--[\s\S]*?-->\s*)*<svg(?:\s|>)/i.test(prefix))return "svg";
  if(head[0]===137&&head[1]===80&&head[2]===78&&head[3]===71)return "png";
  if(head[0]===255&&head[1]===216&&head[2]===255)return "jpg";
  if(prefix.startsWith("GIF8"))return "gif";
  if(prefix.startsWith("RIFF")&&String.fromCharCode(...head.slice(8,12))==="WEBP")return "webp";
  if(/^ftyp(?:avif|avis)/.test(String.fromCharCode(...head.slice(4,12))))return "avif";
  return ({"image/png":"png","image/jpeg":"jpg","image/webp":"webp","image/gif":"gif","image/svg+xml":"svg","image/avif":"avif"})[mime]||"bin";
}
function handleHostMessage(m,s,reply){
  if(m.kind==="reader-device-changed"&&s.id===chrome.runtime.id&&!s.tab){
    forgetDetachedDevice().catch(()=>{});return;
  }
  if(m.kind==="tick"&&s.id===chrome.runtime.id&&!s.tab){tick().catch(()=>{});return;}
  if(["reader-observe","reader-resume","panel-host"].includes(m.kind)&&m.origin!==READER_ORIGIN){
    reply({error:"Reader instance changed."});return;
  }
  if(m.kind==="reader-observe"&&s.id===chrome.runtime.id&&!s.tab&&(!s.url||s.url===chrome.runtime.getURL("background.js"))){
    (async()=>{const jobs=await rpc("jobs");for(const j of jobs)
      if(j.device===m.device&&(m.key?j.key===m.key:ReaderProgress.watchReceipt(j)||j.packageReady&&!j.active))await observeJob(j,m.force===true);
    })().then(()=>reply({ok:true}),()=>reply({ok:false}));return true;
  }
  if(m.kind==="reader-resume"&&s.id===chrome.runtime.id&&!s.tab&&(!s.url||s.url===chrome.runtime.getURL("background.js"))){
    (async()=>{const job=(await rpc("jobs")).find(j=>j.key===m.key&&j.device===m.device);
      if(!job||job.mode==="append"||job.replacedBy||job.receiptIssue)throw Error();
      if(job.packageReady&&job.phase==="upload-paused")await progress(job,undefined,true);
      else if(job.phase==="attention"&&["retry","manual-resume"].includes(job.recoveryAction))await progress(job,undefined,false,true);
      else throw Error();
    })().then(()=>reply({ok:true}),()=>reply({ok:false}));return true;
  }
  if(m.kind!=="panel-host"||s.id!==chrome.runtime.id)return;
  (async()=>{
    const standalone=s.url===chrome.runtime.getURL("panel.html")&&(!s.tab||s.frameId===0);
    // Match the worker's centerPage boundary; native extension panels need not
    // have a tab/frameId. A web-embedded private view still needs its parent grant.
    let center=false;
    try{const u=new URL(s.url);center=(s.documentLifecycle===undefined||s.documentLifecycle==="active")&&
      (s.frameId===0||!s.tab&&s.frameId===undefined)&&u.protocol==="chrome-extension:"&&u.hostname===chrome.runtime.id&&u.pathname==="/center.html";}catch{}
    if(!standalone&&!center&&!(s.url?.split("#")[0]==="chrome-extension://"+chrome.runtime.id+"/frame.html"&&s.frameId>0&&
       await chrome.runtime.sendMessage({kind:"panel-allowed",tab:s.tab.id,doc:s.documentId})))throw Error("Open Reader again.");
    const device=await rpc("device");if(!device||device!==m.device)throw Error("Reader account changed.");
    if(m.op==="target"){
      await navigator.locks.request("reader-local-"+m.key,async()=>{
        if(await rpc("device")!==device)throw Error("Reader account changed.");
        const j=(await rpc("jobs")).find(x=>x.key===m.key&&x.device===device);
        const candidate=j?.review?.targets?.find(t=>t.id===m.target&&t.proof===m.proof);
        if(!j||j.active||!candidate||j.review.receipt!==m.receipt||j.approval&&!ReaderProgress.reviewPolicy(j,j.review).bound)throw Error("Review changed.");
        await ledger(j.key,{phase:"received",active:true,contentDecision:true,blockedReceipt:null,
          targetChoice:{id:candidate.id,proof:candidate.proof,receipt:j.review.receipt,
            accept_partial:!!m.accept_partial,accept_share:!!m.accept_share}},device);
      });
      const job=(await rpc("jobs")).find(j=>j.key===m.key&&j.device===device);await progress(job);
    }else if(m.op==="check"||m.op==="retry"||m.op==="observe"){
      const job=(await rpc("jobs")).find(j=>j.key===m.key&&j.device===device);if(!job)throw Error("Task not found.");
      if(m.op==="observe")await observeJob(job,true);else await progress(job,m.decision,true,m.op==="retry");
    }else if(m.op==="discard"){
      await initialized;
      await navigator.locks.request("reader-local-"+m.key,async()=>{
        if(await rpc("device")!==device)throw Error("Reader account changed.");
        const j=(await rpc("jobs")).find(x=>x.key===m.key&&x.device===device);
        if(!j?.packageReady||j.active||live.has(j.key))throw Error("Transfer is active.");
        const receipt=await (await api(device,"requests/"+j.key)).json();
        if(receipt.id){
          await ledger(j.key,{iid:receipt.id,packageReady:false,binding:null,reviewOnly:true,receiptIssue:null,diagnostic:null,
            stats:{uploadBytes:j.binding?.size},phase:j.mode==="append"?"append-ready":"received",active:j.mode!=="append"},device);
          if(await rpc("device")===device)await erase(j.key);return;
        }
        try{await api(device,"transfers/"+j.key,{method:"DELETE"});}catch(e){if(e.status!==404)throw e;}
        await ledger(j.key,{phase:"cancelled",active:false,packageReady:false,binding:null,diagnostic:null,receiptIssue:null,review:null,recoveryAction:null},device);await erase(j.key);
      });
    }else if((m.op==="download"||m.op==="skill")&&uuid(m.aid)){
      let resp,filename;
      if(m.op==="skill"){
        resp=await api(device,"context/skill?locale="+(m.locale==="zh-CN"?"zh-CN":"en"));
        if(resp.headers.get("Content-Type")?.includes("application/json")){
          if((await resp.json()).builtin!=="/skills/context-acquisition.zip")throw Error("Skill unavailable.");
          resp=await fetch(READER_ORIGIN+"/skills/context-acquisition.zip",{credentials:"omit",redirect:"error",referrerPolicy:"no-referrer"});
        }
        if(!resp.ok||resp.headers.get("Content-Type")?.includes("text/html"))throw Error("Skill unavailable.");
        filename="context-acquisition.zip";
      }else{
        const r=await api(device,`artifacts/${m.aid}/claim`,typed("POST",{session_id:crypto.randomUUID()}));
        const claim=await r.json();if(!uuid(claim.claim))throw Error("Invalid download lease");
        filename=claim.filename;resp=await api(device,`artifacts/${m.aid}/download?claim=${claim.claim}`);
        if(!filename){const match=/filename\*=utf-8''([^;]+)/i.exec(resp.headers.get("Content-Disposition")||"");
          filename=match?decodeURIComponent(match[1]):"conversation.context.zip";}
      }
      const key=crypto.randomUUID();await initialized;const dir=await (await root).getDirectoryHandle(key,{create:true});
      try{
        const f=await dir.getFileHandle("context.zip",{create:true});await resp.body.pipeTo(await f.createWritable());
        if(await rpc("device")!==device)throw Error("Reader account changed.");
        const file=await f.getFile(),magic=new Uint8Array(await file.slice(0,4).arrayBuffer());
        if(magic.join(",")!=="80,75,3,4")throw Error("ZIP unavailable.");
        const url=URL.createObjectURL(file);
        try{const id=await rpc("download",{device,url,filename,skill:m.op==="skill"});downloads.set(id,{key,url});}
        catch(e){URL.revokeObjectURL(url);throw e;}
      }catch(e){await erase(key);throw e;}
    }else throw Error("Unknown operation");
    reply({ok:true});
  })().catch(e=>reply({error:e.message}));return true;
}
chrome.runtime.onMessage.addListener((m,s)=>{
  if(m.kind==="download-ended"&&s.id===chrome.runtime.id&&!s.tab&&downloads.has(m.id)){
    const {key,url}=downloads.get(m.id);downloads.delete(m.id);URL.revokeObjectURL(url);void erase(key);
  }
});
