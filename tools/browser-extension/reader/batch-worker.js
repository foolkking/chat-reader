// Trusted coordinator. Source catalogues are local, partial and never uploaded wholesale.
async function centerPage(s){
  if(s.id!==chrome.runtime.id||s.documentLifecycle!==undefined&&s.documentLifecycle!=="active")return false;
  try{const u=new URL(s.url);
    if((s.frameId===0||!s.tab&&s.frameId===undefined)&&u.protocol==="chrome-extension:"&&u.hostname===chrome.runtime.id&&u.pathname==="/center.html")return true;
  }catch{return false;}
  return (await authorizedFrame(s))?.view==="import";
}
async function liveBatch(t){
  const tab=await chrome.tabs.get(t.tab).catch(()=>null);if(!tab?.url)return false;
  const u=new URL(tab.url);if(u.origin!=="https://chatgpt.com"||u.pathname!==t.path||!ReaderRoutes.eligible(u.pathname))return false;
  const result=await chrome.tabs.sendMessage(t.tab,{kind:"reader-batch-check",path:t.path,nonce:t.nonce,scope:t.scope},{frameId:0}).catch(()=>null);
  return result?.current===true;
}
async function catalogueNames(scope,found,keys){
  if(!/^[a-f0-9]{64}$/.test(scope||""))return {groups:found.groups||{},evidence:found.evidence||{}};
  const cacheKey="reader-project-names:"+scope;
  return navigator.locks.request(cacheKey,async()=>{
    const session=chrome.storage.session,prior=(await session.get(cacheKey))[cacheKey]||[];
    const cache=ReaderRoutes.projectNameCache(prior),evidence={...found.evidence};
    for(const key of keys)evidence[key]||={source:"missing",confidence:"none"};
    const result=cache.merge(scope,{groups:found.groups,evidence},found.at);
    const entries=cache.entries();
    if(JSON.stringify(entries)!==JSON.stringify(prior))await session.set({[cacheKey]:entries});
    return result;
  });
}
chrome.runtime.onMessage.addListener((m,s,reply)=>{
  if(m?.kind==="batch-source-error"&&source(s)){
    (async()=>{await ReaderClient.trust;const snapshot=await chrome.storage.local.get(["batchPlan","batchBacklog","jobs","device"]),{device}=snapshot;
      const batchPlan=ReaderBatch.plans(snapshot).find(p=>p.items.some(i=>i.key===m.attempt&&ReaderBatch.executable(i)));
      if(!ReaderBatch.owned(batchPlan,device,READER_ORIGIN)||batchPlan.source.kind!=="web")return;
      const c=(await chrome.storage.session.get("catalog:"+batchPlan.source.catalog))["catalog:"+batchPlan.source.catalog];
      if(!c||c.tab!==s.tab.id||c.nonce!==m.nonce)return;
      await navigator.locks.request("reader-jobs",async()=>{
        const {device:live,jobs:now=[]}=await chrome.storage.local.get(["device","jobs"]);
        if(!ReaderBatch.owned(batchPlan,live,READER_ORIGIN))return;
        const j=now.find(j=>j.key===m.attempt&&j.batch===batchPlan.id&&j.device===device.id);
        // The capture host owns a more precise terminal fact; this notification is also possible
        // before its ticket opens. Never erase its measurements or overwrite a sealed package.
        if(j&&!j.iid&&!j.packageReady&&["source-starting","reading"].includes(j.phase)){
          const diag=ReaderProgress.sourceDiagnostic(m.diagnostic,ReaderProgress.snapshot(j.step)?.stage||"source");
          Object.assign(j,{active:false,phase:diag.category==="cancelled"?"cancelled":"capture-interrupted",diagnostic:diag,finishedAt:Date.now()});
          await chrome.storage.local.set({jobs:now});
        }
      });
    })().catch(()=>{});return;
  }
  if(!["batch-recent-source","batch-tabs","batch-discover","batch-project-names","batch-capture"].includes(m?.kind))return;
  (async()=>{
    await ReaderClient.trust;
    if(!await centerPage(s))return {};
    if(m.kind==="batch-recent-source"){
      // A source that is not the active tab is safe to choose automatically only
      // if every candidate in this window attests the same account and workspace.
      const win=s.tab?.windowId??(await chrome.windows?.getCurrent?.())?.id;
      if(!Number.isSafeInteger(win))return {};
      const tabs=(await chrome.tabs.query({windowId:win,url:"https://chatgpt.com/*"})).filter(t=>{try{return ReaderRoutes.eligible(new URL(t.url).pathname);}catch{return false;}});
      if(!tabs.length||tabs.length>12||!Array.isArray(m.tabs)||m.tabs.length!==tabs.length||tabs.some(t=>!m.tabs.includes(t.id)))return {};
      const scopes=await Promise.all(tabs.map(t=>chrome.tabs.sendMessage(t.id,{kind:"reader-batch-scope"},{frameId:0}).then(r=>r?.scope,()=>null)));
      if(scopes.some(v=>typeof v!=="string"||!/^[a-f0-9]{64}$/.test(v))||new Set(scopes).size!==1||!await centerPage(s))return {};
      return {tab:tabs.sort((a,b)=>(b.lastAccessed||0)-(a.lastAccessed||0))[0].id};
    }
    if(m.kind==="batch-tabs"){
      const tabs=await chrome.tabs.query({url:"https://chatgpt.com/*"});
      if(!await centerPage(s))return {};
      const list=tabs.filter(t=>{try{const u=new URL(t.url);return u.origin==="https://chatgpt.com"&&ReaderRoutes.eligible(u.pathname);}catch{return false;}});
      const win=s.tab?.windowId??(await chrome.windows?.getCurrent?.())?.id;
      const key="launch-tab:"+win, hint=(await chrome.storage.session.get(key))[key];
      return {tabs:list.map(t=>({id:t.id,title:String(t.title||"ChatGPT").slice(0,160),sameWindow:t.windowId===win,active:t.active===true,preferred:t.id===hint,lastAccessed:t.lastAccessed||0}))};
    }
    if(m.kind==="batch-discover"){
      if(!Number.isSafeInteger(m.tab))throw Error("source-changed");
      const tab=await chrome.tabs.get(m.tab),u=new URL(tab.url);
      if(u.origin!=="https://chatgpt.com"||!ReaderRoutes.eligible(u.pathname))throw Error("source-changed");
      const d=await chrome.tabs.sendMessage(tab.id,{kind:"reader-batch-discover"},{frameId:0});
      if(d?.error)throw Error(d.error);
      if(!d||d.path!==u.pathname||!saveUuid(d.nonce)||!Array.isArray(d.rows)||
        d.rows.some(r=>!r||typeof r.id!=="string"||!/^[\w-]{1,128}$/.test(r.id)||typeof r.title!=="string"))throw Error("source-changed");
      const catalog=crypto.randomUUID(),at=Date.now(),keys=[...new Set(d.rows.map(r=>r.group).filter(ReaderRoutes.groupKey))];
      if(!await centerPage(s))throw Error("source-changed");
      const names=await catalogueNames(d.scope,{...d,at},keys),record={...d,...names,tab:tab.id,at};
      const binding={tab:tab.id,nonce:d.nonce,path:d.path,scope:d.scope,keys};
      await chrome.storage.session.set({["catalog:"+catalog]:record,["name-watch:"+catalog]:binding});
      if(!await centerPage(s)){await chrome.storage.session.remove(["catalog:"+catalog,"name-watch:"+catalog]);throw Error("source-changed");}
      return {...d,...names,observed:d.evidence||{},catalog};
    }
    if(m.kind==="batch-project-names"){
      if(!saveUuid(m.catalog))throw Error("source-changed");
      const key="name-watch:"+m.catalog,binding=(await chrome.storage.session.get(key))[key];
      if(!binding?.scope)throw Error("source-changed");
      const tab=await chrome.tabs.get(binding.tab),url=new URL(tab.url);
      if(url.origin!=="https://chatgpt.com"||url.pathname!==binding.path)throw Error("source-changed");
      const changed=await chrome.tabs.sendMessage(tab.id,{kind:"reader-batch-names",nonce:binding.nonce,path:binding.path,scope:binding.scope,
        revision:m.revision,recheck:m.recheck===true,missing:binding.keys.includes(m.missing)?m.missing:null},{frameId:0});
      if(!changed||changed.error||!await centerPage(s))throw Error("source-changed");
      if(changed.unchanged)return {unchanged:true};
      const names=await catalogueNames(binding.scope,changed,binding.keys);
      if(!await centerPage(s))throw Error("source-changed");
      return {catalog:m.catalog,scope:binding.scope,namesRevision:changed.namesRevision,observed:changed.evidence||{},...names};
    }
    const snapshot=await chrome.storage.local.get(["batchPlan","batchBacklog","device"]),{device}=snapshot;
    const plan=ReaderBatch.plans(snapshot).find(p=>p.id===m.plan);
    if(plan?.id!==m.plan||plan?.device!==device?.id||device?.origin!==READER_ORIGIN||plan.origin!==READER_ORIGIN||plan.user!==device.user||plan.source.kind!=="web")throw Error("owner-changed");
    const item=plan.items.find(i=>i.key===m.key&&ReaderBatch.executable(i));if(!item)throw Error("plan-invalid");
    // A cached import frame can outlive slow API/worker calls. Re-read ownership
    // and the fixed selection, never act on a cancelled or retargeted snapshot.
    const current=async()=>{
      if(!await centerPage(s))throw Error("source-changed");
      const stored=await chrome.storage.local.get(["device","batchPlan","batchBacklog"]),now=stored.device,next=ReaderBatch.plans(stored).find(p=>p.id===m.plan);
      if(now?.id!==device.id||now.user!==device.user||now.origin!==device.origin||
        next?.id!==plan.id||next.device!==device.id||next.user!==device.user||next.origin!==READER_ORIGIN)throw Error("owner-changed");
      const row=next.items.find(i=>i.key===item.key);
      if(!ReaderBatch.executable(row)||row.id!==item.id||row.group!==item.group||row.project!==item.project||
        next.attachments!==plan.attachments||next.source.kind!=="web"||next.source.scope!==plan.source.scope||
        next.source.catalog!==plan.source.catalog)throw Error("plan-invalid");
    };
    const key=await sourceKey(item.id);
    return navigator.locks.request("reader-start:"+key,async()=>{
      await current();
      const {jobs=[]}=await chrome.storage.local.get("jobs");
      const c=(await chrome.storage.session.get("catalog:"+plan.source.catalog))["catalog:"+plan.source.catalog];
      // Retained plans can still carry a project URL slug from an older client.
      const oldGroup=item.group?.startsWith("project:")&&ReaderRoutes.projectId(item.group.slice(8));
      if(!c||!c.scope||c.scope!==plan.source.scope||!c.rows.some(r=>r.id===item.id&&
        (r.group===item.group||oldGroup&&r.group==="project:"+oldGroup))||!await liveBatch(c))throw Error("source-changed");
      const existing=jobs.find(j=>j.device===device.id&&j.sourceKey===key&&j.key!==item.key&&j.mode!=="append"&&pendingSave(j));
      if(existing)throw Error("source-busy");
      const read=async path=>{
        try{return await (await ReaderClient.request(device.id,path)).json();}
        catch(e){if(["TypeError","TimeoutError"].includes(e.name)||[408,429,500,502,503,504].includes(e.status))throw Error("reader-offline");throw e;}
      };
      const caps=await read("capabilities");
      if(!caps.capture||!caps.resumable_capture||caps.import_profile!=="reader-chat-v1")throw Error("upgrade-required");
      const receipt=await read("requests/"+item.key);
      if(!receipt||!Object.hasOwn(receipt,"id")||receipt.id!==null&&!saveUuid(receipt.id))throw Error("receipt-invalid");
      if(receipt.id)return {ok:true,received:receipt.id}; // never start another capture after handoff
      await current();await host();
      if(!await liveBatch(c))throw Error("source-changed");
      await current();
      const ticket=crypto.randomUUID(),t={tab:c.tab,path:c.path,scope:c.scope,nonce:c.nonce,batch:plan.id,sourceId:item.id,
        device:device.id,user:device.user,origin:READER_ORIGIN,project:item.project,existing:item.existing,textOnly:!plan.attachments,sourceKey:key,
        ...(item.replacementOf?{replacementOf:item.replacementOf,expected:jobs.find(j=>j.key===item.replacementOf)?.intent}:{}),
        mode:"save",attempt:item.key,expires:Date.now()+30000};
      if(t.replacementOf&&(!t.expected||t.expected.scope!==t.scope||t.expected.user!==t.user))throw Error("source-changed");
      try{
        await chrome.storage.session.set({["ticket:"+ticket]:t});
        await navigator.locks.request("reader-jobs",async()=>{
          await current();
          const {device:now,jobs:list=[]}=await chrome.storage.local.get(["device","jobs"]);
          if(now?.id!==device.id||now.user!==device.user||now.origin!==device.origin)throw Error("owner-changed");
          const patch={device:device.id,batch:plan.id,sourceKey:key,title:item.title,phase:"source-starting",active:false};
          const before=list.find(j=>j.key===item.key);if(before)Object.assign(before,patch);else list.push({key:item.key,...patch});
          await chrome.storage.local.set({jobs:list});
        });
        await current();
        const r=await chrome.tabs.sendMessage(c.tab,{kind:"reader-batch-capture",id:item.id,path:c.path,scope:c.scope,nonce:c.nonce,
          ticket,attempt:item.key,textOnly:!plan.attachments,verifyOwner:!!t.replacementOf},{frameId:0});
        if(!r?.started)throw Error(r?.error||"source-changed");
      }catch(e){await chrome.storage.session.remove("ticket:"+ticket);throw e;}
      return {ok:true};
    });
  })().then(reply,e=>reply({error:["source-changed","source-busy","owner-changed","plan-invalid","upgrade-required","scope-unverified","receipt-invalid","reader-offline"].includes(e.message)?e.message:"source-unavailable"}));
  return true;
});
