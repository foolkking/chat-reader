// Worker-side grants. A source document may open a fixed private view, never request its contents.
const privatePage = (s, name) => s.id === chrome.runtime.id && s.url === chrome.runtime.getURL(name) && (!s.tab || s.frameId === 0);
const privateView = view => view === "library" || view === "import";
// Chromium resolves dynamic WAR URLs to the stable extension origin in MessageSender.
// Compare that authenticated identity, not getURL()'s per-session public alias.
const framePage = s => {
  if(s.id!==chrome.runtime.id || !s.tab || !(s.frameId>0) || !s.documentId ||
    s.documentLifecycle!==undefined && s.documentLifecycle!=="active")return false;
  try{const u=new URL(s.url);return u.protocol==="chrome-extension:"&&u.hostname===chrome.runtime.id&&u.pathname==="/frame.html"&&!u.search;}
  catch{return false;}
};
async function liveParent(owner) {
  const tab = await chrome.tabs.get(owner.tab).catch(()=>null);
  if (!tab?.url || new URL(tab.url).origin !== "https://chatgpt.com" || new URL(tab.url).pathname !== owner.path) return false;
  const r=await chrome.tabs.sendMessage(owner.tab,{kind:"reader-surface-path",path:owner.path},{documentId:owner.doc}).catch(()=>null);
  return r?.current===true;
}
async function authorizedFrame(s) {
  if (!framePage(s)) return null;
  const key="frame:"+s.documentId, owner=(await ReaderStore.session.get(key))[key];
  return owner && privateView(owner.view) && owner.tab===s.tab.id && await liveParent(owner) ? owner : null;
}
async function sourceView(owner,view) {
  const r=await chrome.tabs.sendMessage(owner.tab,{kind:view==="import"?"reader-open-import":"reader-open-library"},{documentId:owner.doc});
  return {ok:r?.ok===true};
}
async function libraryWindow(tab){
  // A fixed extension document, never an arbitrary URL or a page-supplied target.
  // Keep this fallback outside the webpage: it must not resize or navigate the source.
  return navigator.locks.request("reader-library-window",async()=>{
    const store=ReaderStore.session,key="library-window",saved=(await store.get(key))[key];
    if(chrome.windows&&Number.isSafeInteger(saved)){
      const win=await chrome.windows.get(saved,{populate:true}).catch(()=>null);
      if(win?.type==="popup"&&win.tabs?.some(t=>t.url===chrome.runtime.getURL("panel.html"))){
        if(Number.isSafeInteger(tab?.id))await store.set({["launch-tab:"+win.id]:tab.id});
        await chrome.windows.update(win.id,{focused:true});return;
      }
    }
    if(chrome.windows){
      const win=await chrome.windows.create({url:chrome.runtime.getURL("panel.html"),type:"popup",width:540,height:740,focused:true,
        ...(chrome.extension?.inIncognitoContext?{incognito:true}:{})});
      if(Number.isSafeInteger(win?.id)){
        await store.set({[key]:win.id,...(Number.isSafeInteger(tab?.id)?{["launch-tab:"+win.id]:tab.id}:{})});return;
      }
    }else await chrome.tabs.create({url:chrome.runtime.getURL("panel.html")});
  });
}
chrome.action.onClicked.addListener(async tab => {
  if(Number.isSafeInteger(tab?.id))void ReaderStore.session.set({["launch-tab:"+tab.windowId]:tab.id}).catch(()=>{});
  try{
    const url=new URL(tab?.url);
    if(url.origin==="https://chatgpt.com"&&ReaderRoutes.eligible(url.pathname)){
      const r=await chrome.tabs.sendMessage(tab.id,{kind:"reader-open-library"},{frameId:0});
      if(r?.ok===true)return;
    }
  }catch{}
  await libraryWindow(tab);
});
chrome.runtime.onMessage.addListener((m,s,reply)=>{
  const key = m?.kind;
  if (!["frame-ticket","frame-claim","frame-close","frame-view","frame-ready","panel-allowed","open-center","surface-tab","surface-state","launcher-position"].includes(key)) return;
  (async()=>{
    await ReaderClient.trust;
    if (key==="panel-allowed") {
      if(!privatePage(s,"host.html"))return false;
      const ownerKey="frame:"+m.doc, owner=(await ReaderStore.session.get(ownerKey))[ownerKey];
      return !!(owner&&privateView(owner.view)&&owner.tab===m.tab&&await liveParent(owner));
    }
    if (key==="frame-claim" && framePage(s) && /^[\da-f-]{36}$/.test(m.ticket)) {
      return navigator.locks.request("reader-frame-ticket", async()=>{
        const k="surface:"+m.ticket, owner=(await ReaderStore.session.get(k))[k];
        if(!owner||!privateView(owner.view)||owner.tab!==s.tab.id||owner.expires<Date.now()||!await liveParent(owner))return {};
        if((await ReaderStore.session.get("frame:"+s.documentId))["frame:"+s.documentId])return {};
        await ReaderStore.session.remove(k);await ReaderStore.session.set({["frame:"+s.documentId]:owner});
        return {ok:true,view:owner.view,tab:owner.tab};
      });
    }
    if(key==="frame-close"){
      const owner=await authorizedFrame(s);if(owner)await chrome.tabs.sendMessage(owner.tab,{kind:"reader-collapse"},{documentId:owner.doc});
      return {};
    }
    if(key==="frame-view"){
      if(!privateView(m.view))return {};
      const owner=await authorizedFrame(s);return owner?sourceView(owner,m.view):{};
    }
    if(key==="frame-ready"){
      const owner=await authorizedFrame(s);if(!owner)return {};
      const k="surface-ui:"+owner.doc+":"+owner.view,state=(await ReaderStore.session.get(k))[k];
      return state?{active:state.active,settings:state.settings,revision:state.revision}:{};
    }
    if(key==="open-center"){
      const owner=await authorizedFrame(s);if(owner)return sourceView(owner,"import");
      if(privatePage(s,"panel.html")){
        await chrome.tabs.create({url:chrome.runtime.getURL("center.html")});return {ok:true};
      }
    }
    if(!source(s)||!ReaderRoutes.eligible(m.path||""))return {};
    const owner={tab:s.tab.id,doc:s.documentId,path:m.path,expires:Date.now()+20000};
    if((!s.tab.active&&key!=="surface-state")||!await liveParent(owner))return {};
    if(key==="surface-state"){
      if(!privateView(m.view)||typeof m.active!=="boolean"||!Number.isSafeInteger(m.revision)||m.revision<0)return {};
      return navigator.locks.request("reader-surface-state:"+owner.doc,async()=>{
        const all=await ReaderStore.session.get(null);
        const stateKey="surface-ui:"+owner.doc+":"+m.view;
        if((all[stateKey]?.revision??-1)>m.revision)return {};
        await ReaderStore.session.set({[stateKey]:{...owner,active:m.active,settings:m.active&&m.settings===true,revision:m.revision}});
        for(const [k,v] of Object.entries(all)){
          if(!k.startsWith("frame:")||v.tab!==owner.tab||v.doc!==owner.doc||v.path!==owner.path||v.view!==m.view||(v.revision??-1)>m.revision)continue;
          if(!await liveParent(owner))return {};
          await ReaderStore.session.set({[k]:{...v,revision:m.revision}});
          await chrome.tabs.sendMessage(owner.tab,{kind:"reader-surface-state",active:m.active,settings:m.active&&m.settings===true,revision:m.revision},
            {documentId:k.slice(6)}).catch(()=>{});
        }
        return {ok:true};
      });
    }
    if(key==="launcher-position"){
      const valid=p=>p&&[p.x,p.y].every(n=>Number.isFinite(n)&&n>=0&&n<=1);
      if(Object.hasOwn(m,"position")){
        if(!valid(m.position))return {};
        const position={x:m.position.x,y:m.position.y};
        await ReaderStore.local.set({launcherPosition:position});return {position};
      }
      const p=(await ReaderStore.local.get("launcherPosition")).launcherPosition;
      return {position:valid(p)?{x:p.x,y:p.y}:null};
    }
    if(key==="frame-ticket"){
      // Omitted view keeps the original library caller compatible; explicit invalid values fail closed.
      owner.view=m.view===undefined?"library":m.view;if(!privateView(owner.view))return {};
      const ticket=crypto.randomUUID(),store=ReaderStore.session,all=await store.get(null);
      const stale=Object.entries(all).filter(([k,v])=>(k.startsWith("surface:")&&v.expires<Date.now())||
        ((k.startsWith("surface:")||k.startsWith("frame:")||k.startsWith("surface-ui:"))&&v.tab===owner.tab&&(v.doc!==owner.doc||v.path!==owner.path))).map(([k])=>k);
      if(stale.length)await store.remove(stale);await store.set({["surface:"+ticket]:owner});return {ticket};
    }
    if(key==="surface-tab"){
      if(["outline","library","import"].includes(m.view))await ReaderStore.local.set({surfaceView:m.view});
      return {view:(await ReaderStore.local.get("surfaceView")).surfaceView||"outline"};
    }
    if(key==="open-center")return sourceView(owner,"import");
    return {};
  })().then(reply,()=>reply({}));return true;
});
chrome.tabs.onRemoved.addListener(async tab=>{
  const store=ReaderStore.session,all=await store.get(null);
  const keys=Object.entries(all).filter(([k,v])=>(k.startsWith("surface:")||k.startsWith("frame:")||k.startsWith("surface-ui:"))&&v.tab===tab).map(([k])=>k);
  if(keys.length)await store.remove(keys);
});
