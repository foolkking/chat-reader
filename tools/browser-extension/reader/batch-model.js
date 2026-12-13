// Durable plans contain selected references and fixed targets, never source bodies or credentials.
globalThis.ReaderBatch = (() => {
  const id=v=>typeof v==="string"&&/^[\w-]{1,128}$/.test(v);
  const uuid=v=>typeof v==="string"&&/^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i.test(v);
  const pending=j=>ReaderProgress.holdsSource(j);
  const success=j=>j?.phase==="done";
  function create({device,origin,source,rows,targets,attachments}){
    if(!device?.id||device.origin!==origin||!source||!["archive","web"].includes(source.kind)||!source.scope||!rows.length)throw Error("plan-invalid");
    const seen=new Set();
    const items=rows.map(row=>{
      if(!id(row.id)||seen.has(row.id)||!Object.hasOwn(targets,row.group))throw Error("plan-invalid");seen.add(row.id);
      const target=targets[row.group];if(target!==null&&!uuid(target))throw Error("plan-invalid");
      return {id:row.id,title:String(row.title||"ChatGPT").slice(0,512),group:row.group,project:target,key:crypto.randomUUID(),cancelled:false};
    });
    return {version:1,id:crypto.randomUUID(),device:device.id,user:device.user,origin,source:{...source},attachments:!!attachments,items,created:Date.now(),paused:true};
  }
  function owned(plan,device,origin){return plan?.version===1&&device?.origin===origin&&plan.origin===origin&&plan.device===device.id&&plan.user===device.user;}
  const executable=i=>!!i&&!i.cancelled&&!i.skipped&&!i.keptKey&&!i.conflictKey&&!i.transferredTo;
  const jobKey=i=>i.keptKey||i.key;
  const unsentWait=j=>j?.phase==="waiting-reader"&&!j.active&&!j.iid&&!j.packageReady;
  // Called under reader-batch-plan. A durable choice is not evidence of upload.
  // Transfer its request key (including after a lost acknowledgement); observe a
  // real job without giving the second plan authority to resume or approve it.
  function reconcile(next,plans,jobs){
    const old=new Map(),byKey=new Map(jobs.filter(j=>j.device===next.device).map(j=>[j.key,j]));
    for(const p of plans){
      if(p.device!==next.device||p.origin!==next.origin||p.user!==next.user||p.source.kind!==next.source.kind||p.source.scope!==next.source.scope)continue;
      for(const i of p.items){if(!executable(i)||old.has(i.id))continue;
        const j=byKey.get(i.key);if(!j||unsentWait(j)||pending(j)||j.iid&&j.active)old.set(i.id,{p,i,j});}
    }
    for(const row of next.items){const match=old.get(row.id);if(!match)continue;const {p,i,j}=match;
      const same=i.project===row.project&&p.attachments===next.attachments&&((i.existing??null)===(row.existing??null)||
        j?.iid&&row.approval?.rebind&&row.existing===null)&&
        (p.source.branch??null)===(next.source.branch??null)&&(i.branch??null)===(row.branch??null);
      if(!same){row.conflictKey=i.key;row.keptInPlan=p.id;continue;}
      if(j&&!unsentWait(j)){row.keptKey=i.key;row.keptInPlan=p.id;continue;}
      row.key=i.key;i.transferredTo=next.id;
    }
    return next;
  }
  function candidates(plan,jobs,retry=false){
    return plan.items.filter(item=>{
      if(!executable(item))return false;
      const j=jobs.find(j=>j.key===item.key&&j.device===plan.device);
      if(!j)return !retry;
      if(success(j)||j.replacedBy||j.review||["superseded","review","cancelled","result-unavailable","source-changed","append-ready","append-attention","append-complete","other-transfer"].includes(j.phase))return false;
      if(j.phase==="attention")return retry&&j.recoveryAction==="retry"||!retry&&ReaderProgress.canRecapture(j);
      if(["check","upload-unknown","reconnect"].includes(j.phase)&&!j.packageReady)return false;
      if(j.iid&&!j.active)return false;
      if(!retry&&["capture-interrupted","storage-full","upload-rejected","instance-limit","server-storage"].includes(j.phase))return false;
      return !retry||!j.active&&!["received","source-starting","queued","processing"].includes(j.phase);
    });
  }
  function plans(snapshot){return [snapshot.batchPlan,...(snapshot.batchBacklog||[])].filter(Boolean);}
  function patchPlan(snapshot,plan){
    return snapshot.batchPlan?.id===plan.id?{batchPlan:plan}:{batchBacklog:(snapshot.batchBacklog||[]).map(p=>p.id===plan.id?plan:p)};
  }
  function needsPlan(item,jobs){
    if(item.skipped||item.cancelled)return false;
    if(item.keptKey)return pending(jobs.find(j=>j.key===item.keptKey));
    if(item.conflictKey)return !item.cancelled;
    if(!executable(item))return false;
    const job=jobs.find(j=>j.key===item.key);
    return !job||pending(job)||ReaderProgress.canRecapture(job)||job.recoveryAction==="retry"||
      ["capture-interrupted","storage-full","waiting-reader","source-busy"].includes(job.phase);
  }
  return {create,owned,executable,jobKey,unsentWait,reconcile,pending,success,candidates,plans,patchPlan,needsPlan};
})();
