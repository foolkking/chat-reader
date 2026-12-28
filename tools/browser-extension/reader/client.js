/* global READER_ORIGIN, ReaderPrivateStorage */
const ReaderStore=chrome.extension?.inIncognitoContext?ReaderPrivateStorage():chrome.storage;
globalThis.ReaderClient=(()=>{
  const storage=ReaderStore.local,sites=globalThis.READER_SITES;
  const scopedKeys=["device","destination","jobs","exportJob","seenWarnings","hiddenTasks","sourceLookupDevice","sourceChecks","batchPlan","batchBacklog","batchMappings","importTargets"];
  const trust=Promise.all([chrome.storage.local,chrome.storage.session].map(s=>s.setAccessLevel({accessLevel:"TRUSTED_CONTEXTS"})))
    .then(()=>navigator.locks.request("reader-device",async()=>{
      const {device,readerInstanceOrigin}=await storage.get(["device","readerInstanceOrigin"]);
      // Bind once per execution context. A pending request always retains the
      // original origin, even when another panel switches the instance.
      if(sites?.includes(readerInstanceOrigin))globalThis.READER_ORIGIN=readerInstanceOrigin;
      // All private builds share an extension ID. Updating one to point at
      // another instance must neither display its old ledger nor send a grant.
      const changed=(device&&device.origin!==READER_ORIGIN)||(readerInstanceOrigin!==undefined&&readerInstanceOrigin!==READER_ORIGIN);
      if(changed||readerInstanceOrigin===undefined){
        // Legacy profiles can still hold unbound frame grants, tickets and catalogues.
        // Keep only explicitly attributable credentials on a same-site upgrade.
        const session=ReaderStore.session,{access,pairing}=changed?{}:await session.get(["access","pairing"]);
        await session.clear();
        if(device&&access?.origin===READER_ORIGIN&&access.device===device.id&&access.until>Date.now())await session.set({access});
        if(pairing?.origin===READER_ORIGIN&&pairing.until>Date.now())await session.set({pairing});
      }
      if(changed||!device)await storage.remove(scopedKeys);
      if(readerInstanceOrigin!==READER_ORIGIN)await storage.set({readerInstanceOrigin:READER_ORIGIN});
    }));
  async function boundDevice(){
    const {device,readerInstanceOrigin}=await storage.get(["device","readerInstanceOrigin"]);
    if(readerInstanceOrigin!==READER_ORIGIN||device&&device.origin!==READER_ORIGIN)throw Error("Reader instance changed.");
    return device;
  }
  async function changeSite(value,expectedDevice){
    await trust;
    const input=value.trim().replace(/^https:\/\//i,"").replace(/\/$/,"").toLowerCase();
    const next="https://"+input;
    if(!/^[a-z0-9.-]+(?::[0-9]+)?$/.test(input)||!sites?.includes(next))throw Error("site-invalid");
    if(next===READER_ORIGIN)return false;
    // Respect the import center and offscreen ledger's lock order.
    return navigator.locks.request("reader-batch-plan",()=>navigator.locks.request("reader-jobs",()=>
      navigator.locks.request("reader-device",async()=>{
        const device=await boundDevice();
        if(device?.id!==expectedDevice)throw Error("owner-changed");
        const snapshot=await storage.get(["jobs","batchPlan","batchBacklog","exportJob"]);
        const {jobs=[],exportJob}=snapshot;
        const session=ReaderStore.session,grants=await session.get(null);
        if(grants.pairing?.until>Date.now()||Object.entries(grants).some(([key,t])=>key.startsWith("ticket:")&&t?.expires>Date.now())||
          exportJob&&!exportJob.aid||jobs.some(j=>!j.replacedBy&&(ReaderProgress.holdsSource(j)||ReaderProgress.watchReceipt(j)||
            ReaderProgress.scheduledCheck(j)||j.phase==="other-transfer"))||
          ReaderBatch.plans(snapshot).some(plan=>plan.items.some(item=>ReaderBatch.needsPlan(item,jobs))))throw Error("site-busy");
        await session.clear();
        await storage.set({readerInstanceOrigin:next,device:null});
        await storage.remove(scopedKeys);
        chrome.runtime.reload();
        return true;
      })));
  }
  const enc=new TextEncoder(), b64=bytes=>btoa(String.fromCharCode(...bytes)).replace(/\+/g,"-").replace(/\//g,"_").replace(/=+$/,"");
  const random=()=>b64(crypto.getRandomValues(new Uint8Array(32)));
  async function call(url, opts={}){
    const r=await fetch(READER_ORIGIN+"/api/extension/v1/"+url,{...opts,signal:opts.signal||globalThis.AbortSignal?.timeout(15000),credentials:"omit",redirect:"error",cache:"no-store",referrerPolicy:"no-referrer"});
    if(!r.ok){const e=Error(`Reader: HTTP ${r.status}`);e.status=r.status;throw e;} return r;
  }
  const json=(method,data)=>({method,headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
  async function remember(body){
    await storage.set({device:{origin:READER_ORIGIN,id:body.device_id,user:body.user_id,name:body.account,
      email:typeof body.email==="string"?body.email:null,refresh:body.refresh_token}});
    await ReaderStore.session.set({access:{origin:READER_ORIGIN,token:body.access_token,device:body.device_id,until:Date.now()+body.expires_in*1000-15000}});
  }
  async function connect(){
    await trust;
    return navigator.locks.request("reader-device",async()=>{
      if(await boundDevice())throw Error("Disconnect the current account first.");
      const verifier=random(),state=random(), challenge=b64(new Uint8Array(await crypto.subtle.digest("SHA-256",enc.encode(verifier))));
      const client=chrome.runtime.id, redirect=chrome.identity.getRedirectURL("reader");
      const result=await chrome.identity.launchWebAuthFlow({interactive:true,url:`${READER_ORIGIN}/extension/connect/${client}/${challenge}/${state}`});
      const u=new URL(result);
      if(u.origin+u.pathname!==redirect||u.searchParams.get("state")!==state||!u.searchParams.get("code"))throw Error("Authorization was not confirmed.");
      const response=await call("token",json("POST",{client,code:u.searchParams.get("code"),verifier}));
      await remember(await response.json());await storage.remove(scopedKeys.filter(key=>key!=="device"));
    });
  }
  async function pair(action){
    await trust;
    return navigator.locks.request("reader-device",async()=>{
      const session=ReaderStore.session, client=chrome.runtime.id;
      const device=await boundDevice();
      let p=(await session.get("pairing")).pairing;
      if(p&&(p.origin!==READER_ORIGIN||Date.now()>=p.until)){await session.remove("pairing");p=null;}
      if(device&&action!=="reconnect"&&!p)return {connected:true};
      if((action==="start"||action==="reconnect")&&!p){
        const label=/Edg\//.test(navigator.userAgent)?"Edge":/Chrome\//.test(navigator.userAgent)?"Chrome":"Chromium";
        const r=await (await call("pair/start",json("POST",{client,device_name:"Chat Reader · "+label}))).json();
        p={origin:READER_ORIGIN,secret:r.device_code,code:r.code,until:Date.now()+r.expires_in*1000,after:Date.now()+5000};
        await session.set({pairing:p});
      }
      if(!p)return null;
      const input={client,device_code:p.secret};
      if(action==="cancel"){try{await call("pair/cancel",json("POST",input));}catch(e){if(e.status!==410)throw e;}
        await session.remove("pairing");return null;}
      if(action==="poll"&&Date.now()>=p.after){
        await session.set({pairing:{...p,after:Date.now()+5100}});
        let r;try{r=await (await call("pair/poll",json("POST",input))).json();}
        catch(e){if(e.status===410){await session.remove("pairing");return null;}if(e.status!==429)throw e;}
        if(r?.device_id){
          if(device&&(device.user!==r.user_id||device.origin!==READER_ORIGIN)){
            await storage.remove(scopedKeys.filter(k=>k!=="device"));
          }
          // Old device-bound receipts keep their original owner. Never replay them
          // with a new grant; same-account project mappings are account scoped.
          await remember(r);await session.remove("pairing");return {connected:true};}
      }
      return {code:p.code,until:p.until};
    });
  }
  async function lockedAccess(deviceId,rejected){
      const device=await boundDevice();if(!device||device.id!==deviceId)throw Error("Reconnect this Reader account.");
      const {access}=await ReaderStore.session.get("access");
      if(access?.origin===READER_ORIGIN&&access.device===device.id&&access.until>Date.now()&&access.token!==rejected)return access.token;
      const body=await (await call("token",json("POST",{client:chrome.runtime.id,refresh:device.refresh}))).json();
      if(body.device_id!==device.id||body.user_id!==device.user)throw Error("Account changed.");await remember(body);return body.access_token;
  }
  async function access(deviceId,rejected){
    await trust;
    return navigator.locks.request("reader-device",()=>lockedAccess(deviceId,rejected));
  }
  async function request(device,path,opts={}){
    if(!/^[a-z][a-z0-9/-]*(?:\?[^#]*)?$/i.test(path)||path.includes("..")||path.includes("//"))throw Error("Invalid operation");
    const token=await access(device),send=t=>call(path,{...opts,headers:{...opts.headers,Authorization:"Bearer "+t}});
    try{return await send(token);}catch(e){if(e.status!==401)throw e;const fresh=await access(device,token);
      if(fresh===token)throw e;
      if(opts.method&&opts.method!=="GET")throw Object.assign(Error("Check the original request"),{code:"ACCESS_RENEWED"});
      return send(fresh);}
  }
  async function disconnect(){
    await trust;
    return navigator.locks.request("reader-device",async()=>{
      const device=await boundDevice();
      if(device?.origin===READER_ORIGIN){try{await call("device",{method:"DELETE",headers:{Authorization:"Bearer "+await lockedAccess(device.id)}});}catch(e){if(![401,403,404].includes(e.status))throw e;}}
      await storage.remove(scopedKeys);await ReaderStore.session.clear();
    });
  }
  async function confirmProject(device,name){
    await trust;if(!sameOwner(await boundDevice(),device))throw Error("owner-changed");
    const state=crypto.randomUUID(),url=new URL("/extension/import-project",READER_ORIGIN);
    url.hash=new URLSearchParams({state,owner:device.user,device:device.id,name}).toString();
    const response=await chrome.identity.launchWebAuthFlow({interactive:true,url:url.href});
    const callback=new URL(response),params=new URLSearchParams(callback.hash.slice(1));
    if(callback.origin+callback.pathname!==chrome.identity.getRedirectURL("reader-project")||
      params.get("state")!==state||!/^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i.test(params.get("project")||""))
      throw Error("Project confirmation was not received.");
    if(!sameOwner(await boundDevice(),device))throw Error("owner-changed");
    return params.get("project");
  }
  async function authorizeProjects(device){
    await trust;if(!sameOwner(await boundDevice(),device))throw Error("owner-changed");
    const state=crypto.randomUUID(),path=`/extension/project-access/${encodeURIComponent(device.id)}/${encodeURIComponent(device.user)}/${state}`;
    const response=await chrome.identity.launchWebAuthFlow({interactive:true,url:new URL(path,READER_ORIGIN).href});
    const callback=new URL(response),params=new URLSearchParams(callback.hash.slice(1));
    if(callback.origin+callback.pathname!==chrome.identity.getRedirectURL("reader-project-access")||
      params.get("state")!==state||params.get("device")!==device.id)throw Error("Project permission unconfirmed.");
    const live=(await storage.get("device")).device;
    if(!sameOwner(live,device))throw Error("owner-changed");
    // Callback is not authority. Read the live device-scoped permission again.
    const result=await (await request(device.id,"project-management")).json();
    if(result.allowed!==true)throw Error("Project permission unconfirmed.");
  }
  // Remember only explicitly submitted source identities, not browsing history,
  // bodies, Reader conversation IDs or authority to append. Re-query the live
  // server binding on later visits; never treat this hint as a commit receipt.
  const sameOwner=(a,b)=>!!a&&!!b&&a.id===b.id&&a.user===b.user&&a.origin===b.origin&&b.origin===READER_ORIGIN;
  const sourceDigest=async id=>{
    if(typeof id!=="string"||!/^[\w-]{1,128}$/.test(id))throw Error("Invalid source");
    return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",enc.encode("Reader source v1\0"+id))),
      x=>x.toString(16).padStart(2,"0")).join("");
  };
  async function rememberedSource(device,id){
    const key=await sourceDigest(id),{device:now,sourceChecks:saved}=await storage.get(["device","sourceChecks"]);
    return sameOwner(device,now)&&sameOwner(saved,device)&&Array.isArray(saved.keys)&&saved.keys.includes(key);
  }
  async function rememberSources(device,ids){
    await trust;
    const keys=[];
    for(let i=0;i<ids.length;i+=64)keys.push(...await Promise.all(ids.slice(i,i+64).map(sourceDigest)));
    return navigator.locks.request("reader-device",async()=>{
      const {device:now,sourceChecks:saved}=await storage.get(["device","sourceChecks"]);
      if(!sameOwner(device,now))throw Error("owner-changed");
      const all=new Set(sameOwner(saved,device)&&Array.isArray(saved.keys)?saved.keys.filter(k=>/^[a-f0-9]{64}$/.test(k)):[]);
      for(const key of keys)all.add(key);
      await storage.set({sourceChecks:{id:device.id,user:device.user,origin:device.origin,keys:[...all]}});
    });
  }
  return {connect,pair,disconnect,request,json,trust,boundDevice,access,confirmProject,authorizeProjects,rememberSources,rememberedSource,changeSite};
})();
