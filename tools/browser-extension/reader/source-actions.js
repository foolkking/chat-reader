// Trusted worker only. Source pages receive a small display state, never a Reader id, URL or grant.
const saveUuid=s=>typeof s==="string"&&/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(s);
async function sourceKey(id){const buf=await crypto.subtle.digest("SHA-256",new TextEncoder().encode("Reader source v1\0"+id));
  return Array.from(new Uint8Array(buf),x=>x.toString(16).padStart(2,"0")).join("");}
// A manual find is display-only. Never leave that decision in the source document:
// it can outlive the Reader account. Keep only a few live document scopes, no target IDs or grants.
const manualFinds=new Map();
function manualFound(s,device,key){
  const tab=s.tab.id,p=manualFinds.get(tab);
  if(p&&p.device===device&&p.doc===s.documentId&&p.key===key)return true;
  manualFinds.delete(tab);return false;
}
function rememberFind(s,device,key){
  manualFinds.delete(s.tab.id);
  if(manualFinds.size>=12)manualFinds.delete(manualFinds.keys().next().value);
  manualFinds.set(s.tab.id,{device,doc:s.documentId,key});
}
const pendingSave=j=>ReaderProgress.holdsSource(j);
const recoveryPorts=new Set();
function sourceDisplay(j,attempt){
  if(!j)return "save";
  if(j.phase==="cancelled")return "cancelled";
  if(j.receiptIssue)return j.receiptIssue.category==="auth"?"reconnect":"uncertain";
  if(j.mode==="append"&&j.phase==="append-ready")return "append-ready";
  if(j.mode==="append"&&j.phase==="append-complete")return !j.appendResult?"append-processed":
    j.appendResult.partial||j.partial||Object.values(j.losses||{}).some(Number)?"append-partial":"append-complete";
  if(j.mode==="append"&&j.phase==="append-attention")return "append-review";
  if(j.phase==="done"){
    if(j.partial||j.result?.completeness==="partial"||Object.values(j.losses||{}).some(Number))return "partial";
    if(j.result?.completeness!=="complete"||j.key!==attempt)return "previous";
    return j.result.action==="separate_copy"?"copy":"saved";
  }
  if(j.phase==="review")return "review";
  if(j.phase==="source-starting")return "saving";
  if(["other-transfer","upload-wait"].includes(j.phase))return "queued-upload";
  if(ReaderProgress.scheduledCheck(j))return "recovering";
  if(j.phase==="reconnect")return "reconnect";
  if(["READER_PACKAGE_INVALID","IMPORT_ATTACHMENT_BLOCKED","IMPORT_ATTACHMENT_UNAVAILABLE"].includes(j.diagnostic?.code))return "replace-source";
  if(j.phase==="source-changed")return "review-source";
  if(j.packageReady&&!j.active)return "paused";
  if(j.phase==="upload-unknown"||j.phase==="check")return "uncertain";
  if(j.active)return "saving";
  if(j.mode!=="append"&&["attention","capture-interrupted","storage-full","capture-limit"].includes(j.phase))
    return ["retry","manual-resume"].includes(j.recoveryAction)?"resume":j.diagnostic?.recovery==="review_in_reader"?"review-source":"restart";
  return "failed";
}
async function stillHere(s,path,deviceId,requireForeground=true){
  if(!await currentSource(s.tab.id,s.documentId,path,requireForeground))return false;
  const d=(await ReaderStore.local.get("device")).device;return d?.id===deviceId&&d.origin===READER_ORIGIN;
}
async function act(m,s,path,host,completedExcerpt=false){
  await ReaderClient.trust;
  const {device,destination,jobs=[],sourceLookupDevice}=await ReaderStore.local.get(["device","destination","jobs","sourceLookupDevice"]);
  if(!device||device.origin!==READER_ORIGIN){manualFinds.delete(s.tab.id);return {state:"connect",progressKey:null};}
  const id=path.split("/").filter(Boolean).at(-1);if(!/^[a-z0-9_-]{1,128}$/i.test(id))return {error:"unavailable"};
  const key=await sourceKey(id),same=jobs.filter(j=>j.device===device.id&&j.sourceKey===key),matches=same.filter(j=>j.mode!=="append");
  let j=m.kind==="source-state"?(same.find(j=>j.key===m.attempt&&!j.replacedBy)||same.at(-1)):matches.at(-1);
  if(completedExcerpt)j=matches.at(-1);
  // A completed excerpt is history, not a permanent replacement for the
  // current conversation's save/update control. Pending reviews keep their exit.
  if(m.kind==="source-state"&&j?.mode==="append"&&["append-complete","cancelled"].includes(j.phase)&&m.attempt!==j.key)j=matches.at(-1);
  if(j?.phase==="superseded")j=ReaderProgress.effectiveJob(j,same);
  const dest=destination?.device===device.id?destination:null;
  const knownHere=manualFound(s,device.id,key);
  let state=j?sourceDisplay(j,m.attempt):dest?"save":"destination";
  const api=async(p,opts)=>(await ReaderClient.request(device.id,p,opts)).json();
  const captureRequest=["start","start-append","start-recovery","resume-source"].includes(m.kind);
  if(j&&j.mode!=="append"&&(ReaderProgress.watchReceipt(j)||j.packageReady&&!j.active)&&["source-state","start","start-recovery","resume-source"].includes(m.kind)){
    const before=j.phase;
    await observeReceipts(device.id,j.key,m.kind!=="source-state"||m.revisit===true);
    if(!await stillHere(s,path,device.id,!captureRequest))return {error:"changed"};
    j=(await ReaderStore.local.get("jobs")).jobs?.find(x=>x.key===j.key&&x.device===device.id);
    state=sourceDisplay(j,m.attempt);
    if(m.kind==="start"&&before!==j?.phase&&["done","cancelled","review","result-unavailable"].includes(j?.phase))return {state};
  }
  if(m.kind==="resume-source"){
    if(!j||j.mode==="append"||j.replacedBy||j.receiptIssue||!await stillHere(s,path,device.id,false))return {error:"changed"};
    if(!(j.packageReady&&j.phase==="upload-paused"||j.phase==="attention"&&["retry","manual-resume"].includes(j.recoveryAction)))return {state:sourceDisplay(j,m.attempt)};
    await host();
    const result=await chrome.runtime.sendMessage({kind:"reader-resume",origin:READER_ORIGIN,device:device.id,key:j.key});
    return result?.ok?{ok:true}:{error:"unavailable"};
  }
  if(m.kind==="source-state"){
    let probe=null,manualLookup=false;
    if(j?.mode==="append"&&saveUuid(j.iid)){
      // Returning from Web confirmation must reflect the real receipt, not
      // forever retain the inactive "append-ready" upload record. This is
      // read-only: the source document still cannot confirm or retry an append.
      const rec=await api("imports/"+j.iid);
      if(!await stillHere(s,path,device.id))return {error:"changed"};
      const observed=ReaderProgress.appendReceipt(rec);if(!observed)return {error:"unavailable"};
      if(["append-complete","cancelled"].includes(observed.phase)&&m.attempt!==j.key)return act(m,s,path,host,true);
      j={...j,...observed};
      if(observed.active)j.stats=ReaderProgress.accumulate(j.stats,{serverProgress:observed.percent});
      state=sourceDisplay(j,m.attempt);
    }else if(j?.phase==="done"&&saveUuid(j.iid)){
      // This is a known *Reader receipt*, not a disclosure of passive browsing history.
      const caps=await api("capabilities");
      if(!await stillHere(s,path,device.id))return {error:"changed"};
      let rec;
      try{rec=await api("imports/"+j.iid+(caps.source_details?"?source_details=true":""));}catch(error){if(![404,410].includes(error.status))throw error;}
      if(!await stillHere(s,path,device.id))return {error:"changed"};
      const accessible=rec?.status==="committed"&&saveUuid(rec.conversation_id);
      if(!accessible)state="save";
      if(caps.source_details){
        const found=await api("sources/status",ReaderClient.json("POST",{source_id:id,source_details:true}));
        if(!await stillHere(s,path,device.id))return {error:"changed"};
        const saved=j.sourceSnapshot,current=m.snapshot;
        state=found.conversation_id||found.targets?.length?"previous":found.matches>0?"changed-source":"save";
        const sourceBound=found.intact||caps.preserve_local_append===true&&found.can_update===true;
        if(accessible&&found.conversation_id===rec.conversation_id&&sourceBound&&rec.source_digest&&rec.source_digest===found.source_digest&&ReaderProgress.sourceSnapshotValid(saved)){
          if(!ReaderProgress.sourceSnapshotValid(current))probe={count:saved.count};
          else if(current.scope!==saved.scope)state="changed-source";
          else if(current.digest===saved.digest&&current.count===saved.count)
            state=j.scopeComplete===true&&j.intent?.textOnly===true||rec.result?.completeness==="complete"&&!j.partial&&!Object.values(j.losses||{}).some(Number)?"current":"partial";
          else state=current.count>saved.count&&current.prefix===saved.digest?"update":"changed-source";
        }else if(accessible&&found.conversation_id&&(!sourceBound||found.conversation_id!==rec.conversation_id))state="changed-source";
      }
    }else if(!j&&(sourceLookupDevice===device.id||await ReaderClient.rememberedSource(device,id))){
      // Visiting a source is not consent to report its ID. Unknown local
      // receipts are checked only for an explicitly submitted source or a
      // device with the additional automatic-lookup opt-in.
      manualFinds.delete(s.tab.id); // Fresh authorized evidence supersedes an earlier manual hint.
      const capabilities=await api("capabilities");
      if(!await stillHere(s,path,device.id))return {error:"changed"};
      const optedIn=async()=>(await ReaderStore.local.get("sourceLookupDevice")).sourceLookupDevice===device.id||await ReaderClient.rememberedSource(device,id);
      if(capabilities.source_lookup===true&&await optedIn()){
        const receipt=await api("sources/status",ReaderClient.json("POST",{source_id:id}));
        if(!await stillHere(s,path,device.id))return {error:"changed"};
        if(await optedIn()&&saveUuid(receipt.conversation_id))state="previous";
      }
    }else if(!j&&knownHere){
      if(!await stillHere(s,path,device.id))return {error:"changed"};
      state="previous";
    }else if(!j){
      // No receipt and no automatic lookup. The user may check just this
      // source without changing the device preference or initiating a save.
      manualLookup=true;
    }
    // A display-only fingerprint separates tasks/accounts without disclosing
    // receipt IDs, device IDs or an actionable transfer key to the source page.
    const progressKey=j?await sourceKey("display\0"+device.id+"\0"+j.key):null;
    if(!await stillHere(s,path,device.id))return {error:"changed"};
    return {state,progressKey,...(probe?{probe}:{}),name:dest?.showName?ReaderRoutes.projectName(dest.name,dest.project).slice(0,120):"",canSave:!!dest,
      ...(manualLookup?{manualLookup:true}:{}),
      ...(j?.mode==="append"&&j.phase==="append-complete"&&j.appendResult?.created===true?{created:true}:{}),
      ...(["restart","cancelled"].includes(state)&&(!j?.intent||!dest||j.intent.project!==(dest.project||null)||j.intent.textOnly!==!!dest.textOnly)?{chooseTarget:true}:{}),
      ...(j&&!j.batch&&ReaderProgress.canRecapture(j)?{autoAvailable:true}:{}),...(j?.mode==="append"&&state==="cancelled"?{appendCancelled:true}:{}),
      ...(j?{step:ReaderProgress.snapshot(j.step),stats:ReaderProgress.accumulate(null,j.stats),
        serverUnits:j.phase==="processing"&&j.mode!=="append"?ReaderProgress.serverUnits(j.serverUnits):null,
        taskPhase:["reading","uploading","upload-wait","received","processing","queued","resource-wait","review","done",
          "cancelled","attention","capture-interrupted","upload-paused","upload-unknown","reconnect","check",
          "append-ready","append-complete","append-attention"].includes(j.phase)?j.phase:null,
        diagnostic:ReaderProgress.diagnostic(j.diagnostic),
        startedAt:Number.isSafeInteger(j.startedAt)?j.startedAt:null,
        finishedAt:Number.isSafeInteger(j.finishedAt)?j.finishedAt:null}: {})};
  }
  if(m.kind==="open-saved"||m.kind==="find-saved"){
    let cid;
    if(m.kind==="open-saved"&&j?.phase==="done"&&saveUuid(j.iid)){
      const receipt=await api("imports/"+j.iid);
      // Never substitute the original for a separate copy which has been deleted.
      cid=receipt.status==="committed"?receipt.conversation_id:null;
    }else{
      if(m.kind==="open-saved"&&!j&&!knownHere&&sourceLookupDevice!==device.id&&
          !await ReaderClient.rememberedSource(device,id))return {error:"changed"};
      if((await api("capabilities")).source_lookup!==true)return {error:"unavailable"};
      if(!await stillHere(s,path,device.id))return {error:"changed"};
      cid=(await api("sources/status",ReaderClient.json("POST",{source_id:id}))).conversation_id;
    }
    if(!await stillHere(s,path,device.id))return {error:"changed"};
    if(!saveUuid(cid)){manualFinds.delete(s.tab.id);return {state:"not-found"};}
    if(m.kind==="find-saved")rememberFind(s,device.id,key);
    if(m.kind==="open-saved")await chrome.tabs.create({url:READER_ORIGIN+"/conversations/"+cid});
    return {state:"previous"};
  }
  if(m.kind==="open-append"){
    const appends=same.filter(x=>x.mode==="append"&&saveUuid(x.iid));
    const job=m.attempt?appends.find(x=>x.key===m.attempt):appends.at(-1);
    // A completed background excerpt remains available from its own control;
    // do not steal focus from the second conversation with a new Reader tab.
    const afterCapture=m.afterCapture===true&&saveUuid(m.attempt);
    if(!job||!await stillHere(s,path,device.id,!afterCapture))return {error:"changed"};
    if(afterCapture&&!await currentSource(s.tab.id,s.documentId,path))return {ok:true,deferred:true};
    const s1=await api("imports/"+job.iid);
    if(s1.mode!=="selective_append")return {error:"changed"};
    if(!await stillHere(s,path,device.id))return afterCapture?{ok:true,deferred:true}:{error:"changed"};
    await chrome.tabs.create({url:READER_ORIGIN+"/append-imports/"+job.iid});return {ok:true};
  }
  const excerpt=m.kind==="start-append";
  const automatic=m.kind==="start-recovery";
  if(m.kind!=="start"&&!excerpt&&!automatic)return {error:"unavailable"};
  // Re-read under the start lock so the same source in two tabs cannot issue parallel tickets.
  return navigator.locks.request("reader-start:"+key,async()=>{
    const now=Date.now(),snapshot=await ReaderStore.local.get(["device","destination","jobs"]);
    if(snapshot.device?.id!==device.id||snapshot.device.user!==device.user||snapshot.device.origin!==READER_ORIGIN||
      !excerpt&&dest&&(snapshot.destination?.device!==device.id||snapshot.destination.project!==dest.project))return {error:"changed"};
    const related=(snapshot.jobs||[]).filter(x=>x.device===device.id&&x.sourceKey===key&&(x.mode==="append")===excerpt);
    const job=related.find(x=>!x.replacedBy&&pendingSave(x))||related.at(-1);
    if(job&&pendingSave(job))return {state:sourceDisplay(job,m.attempt)};
    if(automatic&&(!job||job.key!==j?.key||job.batch||!ReaderProgress.canRecapture(job)))return {state:sourceDisplay(job,m.attempt)};
    const all=await ReaderStore.session.get(null);
    for(const [k,t] of Object.entries(all))if(k.startsWith("ticket:")){
      if(t.expires<=now)await ReaderStore.session.remove(k);else if(t.device===device.id&&t.sourceKey===key)return {state:"saving"};
    }
    const c=await api("capabilities");
    if(c.protocol!==1||c.import_profile!=="reader-chat-v1"||!c.capture||excerpt&&!c.selective_append)return {error:"unavailable"};
    if(c.resumable_capture!==true)return {state:"upgrade-required"};
    // An explicit save/update may discover an existing source without a global
    // browsing opt-in. Existing conversations keep their original project; a
    // stale default project must not prevent an otherwise valid update.
    let existing=false,existingId=null,sourceDetails=null;
    if(c.source_lookup===true){
      const found=await api("sources/status",ReaderClient.json("POST",{source_id:id,...(c.source_details?{source_details:true,binding_details:true}:{})}));
      if(!await stillHere(s,path,device.id,false))return {error:"changed"};
      if(!found||!Object.hasOwn(found,"conversation_id")||found.conversation_id!==null&&!saveUuid(found.conversation_id))return {error:"unavailable"};
      existing=saveUuid(found.conversation_id);existingId=found.conversation_id;
      if(c.source_details)sourceDetails=found;
    }
    const original=automatic?job.intent:null;
    if(original&&(original.user!==device.user||original.existing!==existingId))return {state:"restart"};
    if(!excerpt&&!existing&&!dest&&!original&&!sourceDetails?.matches)return {state:"destination"};
    const project=excerpt||existing?null:original?original.project:dest?.project||null;
    const textOnly=!excerpt&&(original?original.textOnly:!!dest?.textOnly);
    if(project&&!(await api("projects")).some(p=>p.id===project&&!p.default)){
      if(!original)await navigator.locks.request("reader-device",async()=>{
        const live=await ReaderStore.local.get(["device","destination"]);
        if(live.device?.id===device.id&&live.device.user===device.user&&live.device.origin===READER_ORIGIN&&live.destination?.device===device.id&&
          live.destination.project===project)await ReaderStore.local.remove("destination");
      });
      return {state:"destination"};
    }
    await host();if(!await stillHere(s,path,device.id,false))return {error:"changed"};
    await ReaderClient.rememberSources(device,[id]);
    if(!await stillHere(s,path,device.id,false))return {error:"changed"};
    const ticket=crypto.randomUUID(),attempt=crypto.randomUUID();
    if(automatic){
      const claimed=await navigator.locks.request("reader-jobs",async()=>{
        const {device:owner,jobs:list=[]}=await ReaderStore.local.get(["device","jobs"]);
        const parent=list.find(x=>x.key===job.key&&x.device===device.id);
        if(owner?.id!==device.id||owner.user!==device.user||owner.origin!==READER_ORIGIN||!ReaderProgress.canRecapture(parent)||
          list.filter(x=>x.device===device.id&&x.sourceKey===key&&x.mode!=="append").at(-1)?.key!==parent.key)return false;
        parent.replacedBy=attempt;parent.recaptureUsed=true;
        list.push({key:attempt,device:device.id,sourceKey:key,mode:"save",phase:"source-starting",active:false,
          replacementOf:parent.key,startedAt:now,intent:original});
        await ReaderStore.local.set({jobs:list});return true;
      });
      if(!claimed)return {state:"saving"};
    }
    await ReaderStore.session.set({["ticket:"+ticket]:{tab:s.tab.id,doc:s.documentId,path,device:device.id,origin:READER_ORIGIN,
      project,mode:excerpt?"append":"save",sourceKey:key,attempt,expires:Date.now()+30000,user:device.user,textOnly,existing:existingId,
      ...(!excerpt&&sourceDetails?{rebind:sourceDetails.rebind,generation:sourceDetails.cleared_generation,
        recoverTarget:sourceDetails.matches===1&&sourceDetails.targets?.length===1?sourceDetails.targets[0]:null}:{}),
      ...(automatic?{replacementOf:job.key,expected:original}:{}),
      extendedSelection:excerpt&&c.selective_append_ranges===true}});
    return {ticket,attempt,textOnly,...(automatic?{verifyOwner:true}:{}),...(excerpt?{extendedSelection:c.selective_append_ranges===true}:{})};
  });
}
globalThis.ReaderSourceAction=act;
// These ports only wake the local control. They never broadcast which chat/account/project changed.
chrome.runtime.onConnect.addListener(port=>{
  if(port.name!=="reader-display"||!source(port.sender))return;
  recoveryPorts.add(port);
  const notify=()=>{try{port.postMessage({refresh:true});}catch{/* document gone */}};
  const wake=(changes,area)=>{if(area==="local"&&(changes.jobs||changes.destination||changes.device||changes.sourceLookupDevice||changes.sourceChecks))notify();};
  // A receipt may settle while this known source document is behind the panel.
  // Only wake its already-connected port; do not query other tabs or their URLs.
  const activated=info=>{if(info.tabId===port.sender.tab.id)notify();};
  ReaderStore.onChanged.addListener(wake);chrome.tabs.onActivated.addListener(activated);
  port.onDisconnect.addListener(()=>{recoveryPorts.delete(port);ReaderStore.onChanged.removeListener(wake);chrome.tabs.onActivated.removeListener(activated);});
});
