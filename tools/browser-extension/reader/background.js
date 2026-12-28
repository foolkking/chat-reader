importScripts("config.js","private-storage.js","client.js","progress.js","batch-model.js","routes.js","surfaces.js","source-actions.js","batch-worker.js","attachment-actions.js");
const HOST="host.html";
async function host(){
  return navigator.locks.request("reader-host",async()=>{
    if(!(await chrome.runtime.getContexts({contextTypes:["OFFSCREEN_DOCUMENT"],incognito:!!chrome.extension?.inIncognitoContext,documentUrls:[chrome.runtime.getURL(HOST)]})).length)
      await chrome.offscreen.createDocument({url:HOST,reasons:["BLOBS","IFRAME_SCRIPTING","WORKERS"],justification:"Selected conversation ZIP transfer and isolated static card rendering; no background page capture."});
  });
}
async function observeReceipts(device,key,force=false){
  await host();
  const result=await chrome.runtime.sendMessage({kind:"reader-observe",origin:READER_ORIGIN,device,key,force});
  if(!result?.ok)throw Error("Receipt unavailable");
}
function source(sender){
  if(sender.id!==chrome.runtime.id||!sender.tab||!sender.documentId||sender.frameId!==0||sender.documentLifecycle!=="active"&&sender.documentLifecycle!==undefined)return false;
  try{return new URL(sender.url).origin==="https://chatgpt.com"&&(!sender.origin||sender.origin==="https://chatgpt.com");}catch{return false;}
}
async function currentSource(tabId,documentId,path,requireForeground=true){
  if(!/^\/(?:g\/[\w-]+\/)?c\/[\w-]{1,128}\/?$/.test(path)||!documentId)return false;
  const tab=await chrome.tabs.get(tabId).catch(()=>null);
  if(!tab?.url||tab.discarded||requireForeground&&!tab.active)return false;
  const u=new URL(tab.url);
  if(u.origin!=="https://chatgpt.com"||u.pathname!==path)return false;
  const r=await chrome.tabs.sendMessage(tabId,{kind:"reader-confirm-path",path,requireForeground},{documentId}).catch(()=>null);
  return r?.current===true;
}
chrome.runtime.onMessage.addListener((m,s,reply)=>{
  if(m?.kind==="source-attachment-download"){
    if(!source(s))return false;
    (async()=>{
      if(!await currentSource(s.tab.id,s.documentId,m.path))return {error:"changed"};
      const url=ReaderAttachments.downloadUrl(m.url),filename=ReaderAttachments.filename(m.filename);
      // Chrome owns the file stream; no whole-file Blob, bearer header, or new host permission.
      const downloadId=await chrome.downloads.download({url,filename,conflictAction:"uniquify",saveAs:true});
      return {ok:true,downloadId};
    })().then(reply,()=>reply({error:"unavailable"}));return true;
  }
  if(s.url===chrome.runtime.getURL(HOST)&&m?.kind==="host-rpc"){
    (async()=>{
      await ReaderClient.trust;
      if(m.op==="site"&&globalThis.READER_SITES&&s.id===chrome.runtime.id&&!s.tab)return READER_ORIGIN;
      if(m.origin!==READER_ORIGIN)throw Error("Reader instance changed.");
      if(m.op==="access")return ReaderClient.access(m.device,m.rejected);
      const bound=await ReaderClient.boundDevice();
      if(m.op==="ticket"){
        const k="ticket:"+m.ticket;
        const issued=(await ReaderStore.session.get(k))[k];
        if(!issued||issued.tab!==m.tab||!m.doc||!issued.batch&&issued.doc!==m.doc)throw Error("Capture expired.");
        return navigator.locks.request("reader-start:"+issued.sourceKey,async()=>{
          const t=(await ReaderStore.session.get(k))[k];
          if(!t||t.sourceKey!==issued.sourceKey)throw Error("Capture expired.");
          await ReaderStore.session.remove(k);
          const snapshot=await ReaderStore.local.get(["device","batchPlan","batchBacklog"]),{device}=snapshot;
          if(t.expires<Date.now()||t.tab!==m.tab||!m.doc||device?.origin!==READER_ORIGIN||t.origin!==READER_ORIGIN||
            t.device!==device.id||t.user!==device.user)throw Error("Capture expired.");
          if(t.batch){
            const plan=ReaderBatch.plans(snapshot).find(p=>p.id===t.batch);
            const item=plan?.items.find(i=>i.key===t.attempt);
            if(plan?.id!==t.batch||plan.device!==device.id||plan.user!==device.user||plan.origin!==READER_ORIGIN||
              !item||item.cancelled||item.skipped||item.id!==t.sourceId||item.project!==t.project||plan.source.scope!==t.scope||
              !await liveBatch(t))throw Error("Capture expired.");
            t.doc=m.doc;
          }
          else if(t.doc!==m.doc||!await currentSource(t.tab,t.doc,t.path,false))throw Error("Capture expired.");
          if(!t.batch)await navigator.locks.request("reader-jobs",async()=>{
            const {device:owner,jobs=[]}=await ReaderStore.local.get(["device","jobs"]);
            if(owner?.id!==t.device||owner.user!==t.user||owner.origin!==READER_ORIGIN)throw Error("Capture expired.");
            const same=jobs.filter(j=>j.device===owner.id&&j.sourceKey===t.sourceKey&&j.mode===t.mode);
            if(same.some(j=>j.key!==t.attempt&&!j.replacedBy&&ReaderProgress.holdsSource(j)))throw Error("Capture already started.");
            const reserved=same.find(j=>j.key===t.attempt);
            if(t.replacementOf&&(!reserved||reserved.phase!=="source-starting"||reserved.replacementOf!==t.replacementOf))throw Error("Capture expired.");
            if(!reserved)jobs.push({key:t.attempt,mode:t.mode,sourceKey:t.sourceKey,device:t.device,phase:"source-starting",active:false,startedAt:Date.now()});
            (reserved||jobs.at(-1)).ticketIssuedAt=Date.now();
            const prior=same.filter(j=>j.key!==t.attempt).at(-1);
            if(prior&&["attention","capture-interrupted","cancelled"].includes(prior.phase)&&!prior.replacedBy)prior.replacedBy=t.attempt;
            await ReaderStore.local.set({jobs});
          });
          return t;
        });
      }
      if(m.op==="device")return bound?.id||null;
      if(m.op==="batch"){if(!bound)return null;const {batchPlan,batchBacklog=[]}=await ReaderStore.local.get(["batchPlan","batchBacklog"]);
        return {id:batchPlan?.id,retained:batchBacklog.map(p=>p.id)};}
      if(m.op==="source-current")return currentSource(m.tab,m.doc,m.path,false);
      if(m.op==="jobs")return bound?(await ReaderStore.local.get("jobs")).jobs||[]:[];
      if(m.op==="saveJobs")return navigator.locks.request("reader-device",async()=>{
        const {device}=await ReaderStore.local.get("device"),id=device?.id;
        if(!id||m.device!==id||device.origin!==READER_ORIGIN)return false;
        await ReaderStore.local.set({jobs:m.jobs.filter(j=>j.device===id)});return true;
      });
      if(m.op==="download"){
        if(!bound||m.device!==bound.id)throw Error("Reader account changed.");
        if(typeof m.url!=="string"||!m.url.startsWith("blob:"+chrome.runtime.getURL("")))throw Error("Invalid artifact");
        let name=String(m.filename||"conversation.context.zip").normalize("NFC")
          .replace(/[<>:"/\\|?*\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]/g,"-").replace(/^[. ]+|[. ]+$/g,"");
        const suffix=m.skill?".zip":".context.zip";
        name=Array.from(name.endsWith(suffix)?name.slice(0,-suffix.length):name).slice(0,100).join("").replace(/[. ]+$/,"")||"Reader";
        if(/^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\.|$)/i.test(name))name="_"+name;
        return chrome.downloads.download({url:m.url,filename:name+suffix,conflictAction:"uniquify",saveAs:true});
      }
      throw Error("Unknown operation");
    })().then(value=>reply({value}),e=>reply({error:e.message,...([401,403,408,429,500,502,503,504].includes(e.status)?{status:e.status}:{}),
      ...(["TypeError","TimeoutError"].includes(e.name)?{code:"NETWORK_UNAVAILABLE"}:{})}));return true;
  }
  if(["start","start-recovery","resume-source","start-append","open-append","source-state","open-saved","find-saved"].includes(m?.kind)&&source(s)&&
    typeof m.path==="string"&&/^\/(?:g\/[\w-]+\/)?c\/[\w-]{1,128}\/?$/.test(m.path)){
    // A trusted content script samples visibility at dispatch. An already
    // foreground click can lose focus during the asynchronous tab round trip.
    const foregroundClick=s.tab.active===true&&m.visibleAtStart===true&&["start","start-append"].includes(m.kind);
    const completedAppend=m.kind==="open-append"&&m.afterCapture===true&&saveUuid(m.attempt);
    currentSource(s.tab.id,s.documentId,m.path,!foregroundClick&&!completedAppend).then(ok=>ok?ReaderSourceAction(m,s,m.path,host):{error:"changed"})
      .then(reply,e=>reply({error:e.status===401?"reconnect":e.status===403?"denied":
      e.status===404?"unavailable":e.readerReason||"offline"}));return true;
  }
  if(m?.kind==="wake"||m?.kind==="observe-tasks"){
    (async()=>{await ReaderClient.trust;if(m.origin!==READER_ORIGIN)return {};if(!privatePage(s,"panel.html")&&!await authorizedFrame(s)&&!await centerPage(s))return {};
      if(m.kind==="observe-tasks"){
        const {jobs=[],device}=await ReaderStore.local.get(["jobs","device"]);
        if(device?.origin===READER_ORIGIN){
          const stopped=jobs.filter(j=>j.device===device.id&&(ReaderProgress.watchReceipt(j)||j.packageReady&&!j.active));
          if(Array.isArray(m.keys)){const keys=new Set(m.keys);for(const j of stopped)if(keys.has(j.key))await observeReceipts(device.id,j.key,true);}
          else if(stopped.length)await observeReceipts(device.id,undefined,true);
        }
      }else await host();
      return {ok:true};})().then(reply,()=>reply({error:"Background unavailable"}));return true;
  }
});
async function wakePending(startup=false){
  await ReaderClient.trust;
  const {jobs:ledger=[],device}=await ReaderStore.local.get(["jobs","device"]);
  if(device?.origin!==READER_ORIGIN)return;
  const jobs=ledger.filter(j=>j.device===device.id);
  if(startup&&jobs.some(ReaderProgress.watchReceipt))await observeReceipts(device.id,undefined,true);
  if(jobs.some(j=>j.active||ReaderProgress.watchReceipt(j)||j.phase==="other-transfer"||j.phase==="source-starting"||ReaderProgress.scheduledCheck(j)&&j.nextCheckAt<=Date.now())){
    await host();await chrome.runtime.sendMessage({kind:"tick"}).catch(()=>{});
  }
  if(!startup&&jobs.some(j=>!j.batch&&ReaderProgress.canRecapture(j)))for(const port of recoveryPorts){
    try{port.postMessage({recover:true});}catch{/* disconnected document */}}
}
chrome.alarms.onAlarm.addListener(a=>{if(a.name==="reader-pending")return wakePending();});
const resumePending=async()=>{await ReaderClient.trust;await chrome.alarms.create("reader-pending",{periodInMinutes:1});
  await wakePending(true);};
chrome.runtime.onInstalled.addListener(()=>resumePending().catch(()=>{}));
chrome.runtime.onStartup.addListener(()=>resumePending().catch(()=>{}));
ReaderStore.onChanged.addListener((changes,area)=>{
  if(area==="local"&&changes.device)
    chrome.runtime.sendMessage({kind:"reader-device-changed"}).catch(()=>{});
});
chrome.downloads.onChanged.addListener(d=>{if(["complete","interrupted"].includes(d.state?.current))
  chrome.runtime.sendMessage({kind:"download-ended",id:d.id}).catch(()=>{});});
