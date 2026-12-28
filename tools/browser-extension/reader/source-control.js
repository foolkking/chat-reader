/* Isolated presentation only. No Reader fetch, storage, page bridge or background capture. */
globalThis.ReaderSourceControl=({pathId,capture,cancel,probe})=>{
  const L=(cn,en)=>navigator.language.startsWith("zh")?cn:en, g=ReaderGlyph;
  const host=document.createElement("div"),shadow=host.attachShadow({mode:"closed"}),style=document.createElement("style");
  style.textContent=`:host{all:initial;position:fixed;inset:auto max(12px,env(safe-area-inset-right)) max(var(--reader-bottom,76px),env(safe-area-inset-bottom)) auto;z-index:9999;
    --paper:#faf9f6;--ink:#27332e;--soft:#52635b;--rule:#d6dad3;--accent:#096c59;--wash:#e9f2ed;--warn:#805018;--focus:#087a68;font:14px/1.4 -apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",system-ui,sans-serif}
    @media(prefers-color-scheme:dark){:host{--paper:#2a2d28;--ink:#ecede7;--soft:#b4c0b5;--rule:#4d534b;--accent:#9edfc6;--wash:#34443a;--warn:#edc78c;--focus:#a1ddc8}}
    *,*::before,*::after{box-sizing:border-box}.bar{display:flex;align-items:stretch;background:var(--paper);color:var(--ink);border:1px solid var(--rule);border-radius:10px;max-width:calc(100vw - 26px)}
    button{border:0;min-height:44px;background:transparent;color:inherit;font:inherit;cursor:pointer}button:focus-visible{outline:2px solid var(--focus);outline-offset:-3px}button:hover:not(:disabled){background:var(--wash)}
    .main{min-width:0;flex:1;display:flex;align-items:center;gap:7px;padding:6px 10px;font-weight:600;border-radius:9px 0 0 9px;text-align:start}.main span,.main small{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
    .read-progress{padding:8px 12px 6px;background:var(--paper);border:1px solid var(--rule);border-bottom:0;border-radius:10px 10px 0 0;color:var(--soft);max-width:calc(100vw - 26px)}
    .read-progress p{margin:0;max-width:32ch;font-size:12px;line-height:1.5;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
    .read-progress progress{display:block;width:100%;height:3px;margin:6px 0 2px;accent-color:var(--accent)}
    .read-progress{width:min(352px,calc(100vw - 26px))}
    :host:has(.read-progress:not([hidden])) .bar{border-radius:0 0 10px 10px}
    :host([data-workspace]:not([data-docked])) .read-progress{display:none}:host([data-workspace]:not([data-docked])) .bar{border-radius:10px}
    :host([data-launcher-position]:not([data-docked])){inset:var(--launcher-y) auto auto var(--launcher-x)}
    :host([data-launcher-position]:not([data-docked])) .menu{max-height:var(--launcher-menu-height);min-width:min(200px,var(--launcher-menu-width));max-width:var(--launcher-menu-width)}
    :host([data-launcher-position][data-menu-below]:not([data-docked])) .menu{top:calc(100% + 4px);bottom:auto}
    :host([data-launcher-position][data-menu-left]:not([data-docked])) .menu{left:0;right:auto}
    :host([data-docked]){position:relative;inset:auto;display:block;width:100%;z-index:auto}
    :host([data-docked]) .bar{border:0;border-radius:0;max-width:100%;background:transparent}
    :host([data-docked]) .read-progress{width:100%;max-width:100%;max-height:min(46dvh,370px);border:0;border-radius:0;border-bottom:1px solid var(--rule)}
    :host([data-import-view]) .read-progress{display:none}
    :host([data-docked]) .main{border-radius:6px}.open-workspace{width:44px;display:grid;place-items:center;border-right:1px solid var(--rule);touch-action:none;user-select:none;cursor:grab}.open-workspace:active{cursor:grabbing}
    .main small{font-weight:400;font-size:12px;max-width:12ch;color:var(--soft)}.bar[data-project=true] .main{border-radius:9px}svg{width:16px;height:16px;flex:none}.main svg{color:var(--accent)}.bar[data-tone=warning] .main svg{color:var(--warn)}
    .toggle{width:44px;flex:none;border-radius:0 9px 9px 0;display:grid;place-items:center;color:var(--soft)}.toggle svg{width:12px}
    .menu{display:grid;position:absolute;right:0;bottom:calc(100% + 4px);padding:4px;background:var(--paper);border:1px solid var(--rule);color:var(--ink);border-radius:8px;min-width:min(200px,90vw);max-width:calc(100vw - 26px);max-height:var(--reader-menu-room,65dvh);overflow:auto;overscroll-behavior:contain}
    :host([data-concealed])>:not(.restore){display:none!important}:host([data-concealed]):has(.restore[hidden]){display:none!important}
    .restore{position:fixed;left:50%;bottom:max(12px,env(safe-area-inset-bottom));transform:translateX(-50%);width:max-content;max-width:calc(100vw - 24px);display:flex;align-items:center;gap:8px;background:var(--paper);color:var(--ink);border:1px solid var(--rule);border-radius:8px;padding:0 12px;font-size:13px}
    .restore button{flex:none;color:var(--accent);font-weight:600}
    .menu button{padding:6px 10px;text-align:left;border-radius:4px}.spin{animation:turn 1.1s linear infinite}@keyframes turn{to{transform:rotate(360deg)}}@media(prefers-reduced-motion:reduce){.spin{animation:none}}[hidden]{display:none!important}`;
  const make=(tag,cls)=>{const n=document.createElement(tag);n.className=cls;return n;},bar=make("div","bar"),main=make("button","main"),toggle=make("button","toggle"),menu=make("div","menu"),openWorkspace=make("button","open-workspace");
  openWorkspace.type="button";openWorkspace.textContent="☰";openWorkspace.setAttribute("aria-label",L("打开 Chat Reader 工作区","Open Chat Reader workspace"));
  openWorkspace.onclick=e=>{if(e.isTrusted)globalThis.ReaderOpenWorkspace?.("outline");};
  const placeLauncher=globalThis.ReaderLauncher?.(openWorkspace,host);
  globalThis.ReaderFocusWorkspace=()=>{if(!host.isConnected||openWorkspace.hidden||host.hasAttribute("data-concealed"))return false;openWorkspace.focus({preventScroll:true});return true;};
  main.type=toggle.type="button";menu.hidden=true;toggle.append(g("chevron"));toggle.title=L("其他操作","Other actions");toggle.setAttribute("aria-label",toggle.title);toggle.setAttribute("aria-expanded","false");
  const progressBox=make("div","read-progress"),progressText=make("p",""),meter=make("progress",""),phaseLive=make("span","");
  progressBox.hidden=true;meter.hidden=true;progressText.id="reader-transfer-description";meter.setAttribute("aria-hidden","true");
  phaseLive.setAttribute("role","status");phaseLive.style.cssText="position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)";
  progressBox.append(progressText,meter);bar.append(openWorkspace,main,toggle);shadow.append(style,progressBox,bar,menu,phaseLive);
  let step=null,announced="",stats={},taskPhase=null,serverUnits=null,progressKey=null,chooseTarget=false,automaticPending=false,appendCancelled=false;
  const handedOff=()=>["upload","upload-wait"].includes(step?.stage);
  function resetProgress(){stats={};taskPhase=null;serverUnits=null;step=null;announced="";showProgress(null);}
  function showProgress(value){
    const previous=step?.stage;step=ReaderProgress.snapshot(value);stats=ReaderProgress.accumulate(stats,step);
    if(busy&&step?.stage==="upload-wait"){state="queued-upload";taskPhase="upload-wait";paint();}
    else if(busy&&state==="queued-upload"&&step?.stage==="upload"){state="saving";taskPhase="uploading";paint();}
    const zh=navigator.language.startsWith("zh"),server=["received","processing","queued","resource-wait"].includes(taskPhase);
    const progress={step,stats,phase:taskPhase,serverUnits};
    progressText.textContent=state==="saving"?(serverUnits?ReaderProgress.batchText(progress,zh):ReaderProgress.currentText(progress,zh)):
      state==="cancelled"?L("上次导入已取消","Last import cancelled"):state==="restart"?L("上次未能导入","Last import did not finish"):
      state==="uncertain"?L("Reader 尚未确认结果，可先导入其他对话。","Reader has not confirmed yet. You can import other conversations."):"";
    progressBox.hidden=!progressText.textContent;
    meter.hidden=!step?.total||state!=="saving"||server;
    toggle.disabled=busy&&handedOff();
    if(step?.total){meter.max=step.total;meter.value=step.done||0;}
    const announcement=state+":"+(step?.stage||"")+":"+(taskPhase||"")+":"+(serverUnits?.stage||"")+":"+created;
    if(announcement!==announced){announced=announcement;phaseLive.textContent=progressText.textContent||
      (["queued-upload","saved","copy","partial","current","update","changed-source","append-complete","append-partial"].includes(state)?displayName()[0]:"");}
    if(!progressBox.hidden)main.setAttribute("aria-describedby",progressText.id);else main.removeAttribute("aria-describedby");
    if(previous!==step?.stage&&!menu.hidden)fillMenu();
  }
  const names={project:[L("导入到 Reader","Import to Reader"),"upload"],checking:[L("正在核对…","Checking…"),"spin"],save:[L("保存到 Reader","Save to Reader"),"upload"],saving:[L("正在保存…","Saving…"),"spin"],
    saved:[L("检查并更新","Check for updates"),"upload"],copy:[L("检查并更新","Check for updates"),"upload"],
    current:[L("前往 Reader","Open in Reader"),"external"],update:[L("追加更新","Append updates"),"upload"],
    "changed-source":[L("核对更新","Review update"),"warning"],
    "append-ready":[L("在 Reader 继续追加","Continue append in Reader"),"external"],
    "append-complete":[L("追加已完成","Append completed"),"ok"],
    "append-partial":[L("可用内容已追加","Available content appended"),"warning"],
    "append-review":[L("重新核对追加","Review append again"),"warning"],
    "append-processed":[L("查看追加结果","View append result"),"book"],
    restart:[L("重新导入","Import again"),"upload"],recovering:[L("正在恢复…","Recovering…"),"clock"],
    resume:[L("继续原导入","Resume import"),"upload"],"review-source":[L("核对导入内容","Review import"),"book"],
    "replace-source":[L("重新选择来源","Choose source again"),"folder"],"queued-upload":[L("等待上传","Waiting to upload"),"clock"],
    cancelled:[L("重新导入","Import again"),"upload"],
    previous:[L("检查并更新","Check for updates"),"upload"],partial:[L("核对缺失内容","Review missing content"),"warning"],
    review:[L("需要确认","Review save"),"warning"],uncertain:[L("核对保存结果","Check save result"),"warning"],
    unavailable:[L("此实例未启用保存","Capture unavailable"),"warning"],paused:[L("继续上传","Resume upload"),"upload"],
    "upgrade-required":[L("请先更新 Reader","Update Reader first"),"warning"],
    failed:[L("重试","Try again"),"upload"],connect:[L("连接 Reader","Connect Reader"),"book"],
    destination:[L("选择保存位置","Choose destination"),"folder"],reconnect:[L("重新连接 Reader","Reconnect Reader"),"warning"]};
  const messages={offline:L("连接不到 Reader，可重试。","Cannot reach Reader. Try again."),changed:L("来源或账号已切换。","Source or account changed."),
    unavailable:L("此 Reader 未提供该功能。","This Reader does not offer this feature."),denied:L("Reader 未允许此操作。","Reader did not allow this action."),
    reconnect:L("请重新连接 Reader。","Reconnect to Reader."),panel:L("请从工具栏打开 Chat Reader。","Open Chat Reader from the toolbar."),
    "not-found":L("没有可打开的已存版本。","No accessible saved version.")};
  let route="",attempt="",attemptSample=null,state="checking",name="",busy=false,revision=0,readSequence=0,watch=null,hint="",redraw="";
  let created=false,manualLookup=false;
  function displayName(){
    if(created&&state==="append-complete")return [L("已新建对话","Conversation created"),"ok"];
    if(created&&state==="append-partial")return [L("已新建对话，部分内容缺失","Created with missing content"),"warning"];
    return names[state]||names.save;
  }
  const projectHome=()=>!!globalThis.ReaderRoutes?.projectHome(location.pathname);
  const send=(kind,extra={})=>chrome.runtime.sendMessage({kind,path:location.pathname,...extra});
  const surface=globalThis.ReaderSurfaceState;
  host.toggleAttribute("data-workspace",!!surface);
  function place(){
    const dock=surface?.get(),target=dock?.open&&dock.slot?.isConnected?dock.slot:document.body;
    if(!target||!route)return;
    const isDocked=target!==document.body;
    host.toggleAttribute("data-import-view",isDocked&&dock.view==="import");host.toggleAttribute("data-docked",isDocked);openWorkspace.hidden=isDocked;
    if(host.parentNode!==target)target.append(host);
    placeLauncher?.();
  }
  surface?.subscribe(()=>{place();});
  function paint(){
    const key=JSON.stringify([state,name,busy,hint,created,manualLookup]);if(key===redraw)return;redraw=key;
    const [word,ico]=displayName(),a=g(ico);
    if(ico==="spin")a.classList.add("spin");const t=make("span","");t.textContent=word;main.replaceChildren(a,t);
    if(state==="save"&&name){const sm=make("small","");sm.textContent="· "+name;main.append(sm);}
    const aria=[word,state==="save"&&name,hint].filter(Boolean).join(" · ");main.title=aria;main.setAttribute("aria-label",aria);
    main.disabled=busy||state==="saving"||state==="checking"||state==="recovering"||state==="queued-upload";bar.dataset.tone=["partial","append-partial","review","uncertain","failed","reconnect"].includes(state)?"warning":"normal";
    toggle.hidden=state==="project";bar.dataset.project=String(state==="project");
    toggle.disabled=busy&&handedOff();
    if(!menu.hidden)fillMenu();
  }
  function closeMenu(focus=false){menu.hidden=true;toggle.setAttribute("aria-expanded","false");if(focus)toggle.focus();}
  globalThis.ReaderCloseSaveMenu=()=>{note.hidden=true;closeMenu();};
  function menuButton(cn,en,action){
    const b=make("button","");b.type="button";b.textContent=L(cn,en);
    b.onclick=e=>{if(!e.isTrusted)return;closeMenu(true);action();};
    return b;
  }
  async function panel(){if(globalThis.ReaderOpenLibrary){globalThis.ReaderOpenLibrary();return;}
    const r=await send("open-panel").catch(()=>null);if(!r?.ok){hint=messages.panel;paint();}}
  async function openImport(){
    const path=route,r=await send("open-center").catch(()=>null);
    if(path===route&&!r?.ok){hint=messages.panel;paint();note.textContent=hint;note.hidden=false;}
  }
  let pendingVisit;
  function checkVisit(){
    if(!route||!host.isConnected||busy||document.visibilityState==="hidden")return;
    // A visible tab can receive both focus and visibilitychange. Only share
    // the same in-flight visit. A device/job refresh advances readSequence.
    if(pendingVisit?.sequence===readSequence&&pendingVisit.revision===revision)return;
    const result=refresh(true),visit={sequence:readSequence,revision};
    pendingVisit=visit;
    void result.finally(()=>{if(pendingVisit===visit)pendingVisit=null;});
  }
  async function refresh(revisit=false){
    if(!route||!host.isConnected||busy||document.visibilityState==="hidden")return;const path=route,n=++readSequence;
    if(projectHome()){state="project";hint=name="";resetProgress();paint();return;}
    let r=await send("source-state",{attempt,revisit}).catch(()=>null);if(path!==route||n!==readSequence||busy)return;
    if(r?.probe&&probe){
      state="previous";paint();const snapshot=await probe(r.probe.count,{force:revisit});
      if(path!==route||n!==readSequence||busy)return;
      if(snapshot)r=await send("source-state",{attempt,snapshot}).catch(()=>null);
      else r={...r,state:"previous"};
      if(path!==route||n!==readSequence||busy)return;
    }
    if(!r){state="uncertain";hint=messages.offline;showProgress(null);paint();return;}
    if(r.error==="changed")return;
    if(["previous","current","update","partial","changed-source","saved","copy"].includes(state)&&
        ["save","destination","connect","reconnect"].includes(r.state)){
      // A receipt menu belongs to the old binding. Do not replace its focused
      // action in place with a command targeting a different account.
      if(!menu.hidden)closeMenu(menu.contains(shadow.activeElement));
      note.hidden=true;
    }
    manualLookup=r.manualLookup===true;
    name=r.name||"";hint=r.error?messages[r.error]||"":"";state=r.state||(["denied","reconnect"].includes(r.error)?"reconnect":r.error==="unavailable"?"unavailable":r.error==="offline"?"uncertain":"failed");
    chooseTarget=!!r.chooseTarget;automaticPending=!!r.autoAvailable;appendCancelled=!!r.appendCancelled;created=r.created===true;
    if(Object.hasOwn(r,"progressKey")){
      if(r.progressKey!==progressKey)resetProgress();
      progressKey=r.progressKey;
    }
    if((["connect","reconnect","unavailable"].includes(state)||r.error==="denied")&&!r.stats){resetProgress();progressKey=null;attempt="";attemptSample=null;}
    if(r.stats)stats=ReaderProgress.accumulate(stats,r.stats);
    if(Object.hasOwn(r,"taskPhase"))taskPhase=r.taskPhase;
    serverUnits=taskPhase==="processing"?ReaderProgress.serverUnits(r.serverUnits):null;
    showProgress(r.step||step);paint();
    // Preserve this attempt's final acknowledgement once; subsequent visits
    // and receipt updates describe the whole conversation again.
    if(["append-complete","append-partial","append-processed"].includes(state)||state==="cancelled"&&appendCancelled){
      attempt="";attemptSample=null;
    }
  }
  function connectWatch(){
    if(watch||!route||projectHome())return;
    try{const p=chrome.runtime.connect({name:"reader-display"});watch=p;p.onMessage.addListener(async message=>{
      await refresh();if(message?.recover&&automaticPending&&!busy&&document.visibilityState==="visible")void doSave(true);
    });
      p.onDisconnect.addListener(()=>{void chrome.runtime.lastError;if(watch===p)watch=null;});}catch{/* extension reloaded */}
  }
  async function doSave(automatic=false){
    if(busy||!route)return;const rev=revision,path=route;busy=true;state="saving";hint="";
    globalThis.ReaderPauseNavigationForCapture?.();
    resetProgress();progressKey=null;attempt="";attemptSample=null;showProgress({stage:"source"});paint();
    try{
      await capture(id=>{if(path===route&&rev===revision){attempt=id;attemptSample=ReaderPageIndex.sample();}},false,null,p=>{if(path===route&&rev===revision)showProgress(p);},automatic);
      if(path===route&&rev===revision){busy=false;await refresh();}
    }catch(e){
      if(path!==route)return;busy=false;
      if(e.displayState){state=e.displayState;resetProgress();paint();if(!automatic&&["destination","connect","review","review-source"].includes(state))await panel();}
      else{await refresh();if(["save","failed","destination"].includes(state)){
        hint=L("未能导入，可重试。","Could not import. Try again.");state="failed";paint();note.textContent=hint;note.hidden=false;}}
    }finally{if(path===route){busy=false;paint();}}
  }
  async function saved(kind){
    const current=route,find=kind==="find-saved",prior=state,n=++readSequence;
    if(find){state="checking";hint="";paint();}
    const r=await send(kind).catch(()=>null);
    if(current!==route||n!==readSequence||busy)return;
    if(find)state=prior;
    if(r?.state==="previous"){
      // Opening an old result is not a new save or freshness check.
      hint="";
      if(find){
        manualLookup=false;state="previous";paint();
        if(shadow.activeElement===toggle&&document.visibilityState==="visible"){
          fillMenu();menu.hidden=false;toggle.setAttribute("aria-expanded","true");
          menu.querySelector("[data-open-saved]")?.focus({preventScroll:true});
        }
        return;
      }
    }else{
      if(r?.error==="changed"){if(find){paint();void refresh();}return;}
      if(r?.state==="not-found"&&!find){attempt="";state="save";}
      else if(r?.error==="reconnect")state="reconnect";
      hint=messages[r?.error||r?.state]||messages.offline;
    }
    paint();if(hint){note.textContent=hint;note.hidden=false;}
  }
  async function append(){
    if(busy||!route)return;const current=route,rev=revision;busy=true;state="saving";hint="";note.hidden=true;paint();
    globalThis.ReaderPauseNavigationForCapture?.();
    resetProgress();progressKey=null;attempt="";attemptSample=null;showProgress({stage:"source"});
    try{await capture(id=>{if(current===route&&rev===revision){attempt=id;attemptSample=ReaderPageIndex.sample();}},
      true,null,p=>{if(current===route&&rev===revision)showProgress(p);});}
    catch(e){if(current===route&&e.name!=="AbortError"){note.textContent=e.displayState==="connect"?messages.reconnect:L("追加未完成，请重新核对所选消息。","Append did not finish. Review your selection.");note.hidden=false;}}
    finally{if(current===route){busy=false;await refresh();paint();}}
  }
  async function openAppend(){
    const current=route,r=await send("open-append",{attempt}).catch(()=>null);
    if(current===route&&!r?.ok){note.textContent=messages[r?.error]||messages.offline;note.hidden=false;}
  }
  const note=make("div","menu");note.setAttribute("role","status");note.style.padding="10px";note.hidden=true;shadow.append(note);
  // Conceal presentation, not the task. Keep ownership of the folded launcher
  // so the standalone navigation handle doesn't reappear in its place.
  const restore=make("div","restore"),undo=make("button","");let restoreTimer;
  restore.hidden=true;restore.setAttribute("role","status");undo.type="button";undo.textContent=L("撤销","Undo");
  restore.append(L("已隐藏。点工具栏的 Chat Reader 图标可恢复。","Hidden. Use the Chat Reader toolbar icon to restore."),undo);shadow.append(restore);
  function reveal(focus=false){
    clearTimeout(restoreTimer);restore.hidden=true;host.removeAttribute("data-concealed");placeLauncher?.();
    if(focus)toggle.focus({preventScroll:true});
  }
  function conceal(){
    if(busy||!route)return;
    globalThis.ReaderCloseOverlay?.();host.setAttribute("data-concealed","");restore.hidden=false;
    clearTimeout(restoreTimer);restoreTimer=setTimeout(()=>{restore.hidden=true;},5000);
  }
  undo.onclick=e=>{if(e.isTrusted)reveal(true);};
  main.onclick=e=>{if(!e.isTrusted||busy)return;note.hidden=true;
    if(["project","replace-source"].includes(state))void openImport();
    else if(["append-ready","append-complete","append-partial","append-review","append-processed"].includes(state))void openAppend();
    else if(["previous","saved","copy","partial","update","changed-source"].includes(state))void doSave();
    else if(state==="current")void saved("open-saved");
    else if(state==="cancelled"&&appendCancelled)void append();
    else if(["resume","paused"].includes(state))void send("resume-source").then(r=>r?.ok?refresh():panel()).catch(()=>refresh());
    else if(["cancelled","restart"].includes(state)&&chooseTarget){
      closeMenu();menu.replaceChildren(
        menuButton("按当前保存设置重新导入","Import again with current settings",doSave),
        menuButton("查看或更改保存位置","Review or change destination",panel));
      menu.hidden=false;toggle.setAttribute("aria-expanded","true");menu.firstElementChild.focus();
    }else if(["save","cancelled","restart","failed"].includes(state))void doSave();
    else if(state==="uncertain")void refresh(true);
    else void panel();};
  function fillMenu(){
    // A receipt can arrive between pointerdown and click. Keep unchanged
    // commands attached, including their keyboard focus and accessibility IDs.
    const focused=menu.contains(shadow.activeElement)?shadow.activeElement:null;
    const existing=new Map([...menu.children].map(b=>[b.textContent,b])),next=[];
    function menuAction(cn,en,action){
      const button=existing.get(L(cn,en))||menuButton(cn,en,action);
      next.push(button);return button;
    }
    if(!busy&&["append-ready","append-complete","append-partial","append-review","append-processed"].includes(state))
      menuAction("保存或更新当前对话","Save or update this conversation",doSave);
    if(!busy&&!["connect","reconnect","checking","unavailable"].includes(state))menuAction("选择消息追加到…","Select messages and append to…",append);
    if(!busy&&manualLookup&&["save","destination"].includes(state))
      menuAction("查找已存版本","Find saved version",()=>saved("find-saved"));
    if(!busy&&["previous","saved","copy","partial","update","changed-source"].includes(state)){
      menuAction("打开已存版本","Open saved version",()=>saved("open-saved")).dataset.openSaved="";
    }
    // The host owns delivery after the archive is sealed. Closing this source page
    // must not pretend to cancel a request already acknowledged by Reader.
    if(busy&&!handedOff())menuAction("取消未发送的读取","Cancel capture before delivery",cancel);
    if(!busy)menuAction("批量导入…","Batch import…",openImport);
    if(["connect","reconnect"].includes(state))menuAction("连接 Reader","Connect Reader",panel);
    if(!busy)menuAction("在此对话隐藏悬浮条","Hide toolbar for this chat",conceal);
    for(const button of existing.values())if(!next.includes(button))button.remove();
    next.forEach((button,i)=>{if(menu.children[i]!==button)menu.insertBefore(button,menu.children[i]||null);});
    if(!menu.childElementCount){closeMenu();return;}
    if(focused&&!menu.contains(focused))menu.firstElementChild.focus({preventScroll:true});
  }
  toggle.onclick=e=>{if(!e.isTrusted)return;note.hidden=true;if(!menu.hidden){closeMenu(true);return;}fillMenu();
    if(!menu.childElementCount){closeMenu(true);return;}
    menu.hidden=false;toggle.setAttribute("aria-expanded","true");menu.querySelector("button")?.focus();};
  shadow.addEventListener("keydown",e=>{if(e.key==="Escape"&&(!menu.hidden||!note.hidden)){e.preventDefault();e.stopPropagation();note.hidden=true;closeMenu(true);}});
  shadow.addEventListener("pointerdown",e=>e.stopPropagation());
  document.addEventListener("pointerdown",e=>{if(e.target!==host){note.hidden=true;closeMenu();}},{passive:true});
  function mount(){
    const path=pathId()?location.pathname:"",changed=path!==route;
    if(changed){reveal();cancel();revision++;route=path;attempt="";attemptSample=null;busy=false;manualLookup=false;hint=name="";state="checking";closeMenu();note.hidden=true;
      if(watch){watch.disconnect();watch=null;}resetProgress();progressKey=null;redraw="";}
    if(!route){if(host.isConnected)host.remove();surface?.update({hasControl:false});return;}
    if(changed||!host.isConnected){place();paint();connectWatch();checkVisit();}
    surface?.update({hasControl:true});
  }
  let readingSample=ReaderPageIndex.sample(),sourceChangedTimer;
  function stale(){
    // Mounting earlier turns is not a new branch. Use the same content/branch
    // evidence as capture; otherwise ordinary virtual scrolling discards both
    // the receipt identity and every subsequent progress callback.
    const sample=ReaderPageIndex.sample();if(sample===readingSample)return;readingSample=sample;
    if(busy&&!attempt||attempt&&sample===attemptSample)return;
    attempt="";attemptSample=null;revision++;readSequence++;
    if(["saved","copy","current","partial"].includes(state))state="previous";resetProgress();paint();
    clearTimeout(sourceChangedTimer);sourceChangedTimer=setTimeout(()=>void refresh(),700);
  }
  const messageArea="[data-message-id],[data-chatgpt-search-message-ids],[data-message-author-role],[data-talvt-turn-state],[data-current-node-id],[data-testid='stop-button']";
  new MutationObserver(changes=>{mount();if(!route)return;
    if(changes.some(m=>["data-current-node-id","data-talvt-turn-state","data-testid"].includes(m.attributeName)||
      m.target.parentElement?.closest(messageArea)||m.target.closest?.(messageArea)||
      [...m.addedNodes,...m.removedNodes].some(n=>n.matches?.(messageArea)||n.querySelector?.(messageArea))))stale();
  }).observe(document.documentElement,{childList:true,subtree:true,characterData:true,attributes:true,
    attributeFilter:["data-message-id","data-chatgpt-search-message-ids","data-message-author-role","data-talvt-turn-state","data-current-node-id","data-testid"]});
  const revisit=()=>{if(document.visibilityState==="visible"){mount();connectWatch();checkVisit();}};
  addEventListener("popstate",mount);
  // Initial navigation is covered by mount(). A bfcache return reuses the
  // document and must check the current account and receipt again.
  addEventListener("pageshow",event=>{if(event.persisted)revisit();});
  addEventListener("focus",revisit);
  document.addEventListener("visibilitychange",revisit);
  // A suspended MV3 worker may have lost its display port. Only this visible
  // source's previously authorized operation is eligible; never enumerate tabs.
  const recoveryClock=setInterval(async()=>{
    if(!route||busy||projectHome()||!progressKey||document.visibilityState!=="visible"||
      !["saving","recovering","uncertain","restart","resume","queued-upload"].includes(state))return;
    const path=route;connectWatch();await refresh();
    if(path===route&&automaticPending&&!busy&&document.visibilityState==="visible")void doSave(true);
  },60000);
  addEventListener("pagehide",()=>{clearInterval(recoveryClock);clearTimeout(sourceChangedTimer);},{once:true});
  chrome.runtime.onMessage.addListener((m,s,reply)=>{
    if(s.id!==chrome.runtime.id||s.tab)return;
    if(m?.kind==="reader-open-library"||m?.kind==="reader-toggle")reveal();
    if(m?.kind==="reader-confirm-path"){
    reply({current:!!pathId()&&location.pathname===m.path&&(m.requireForeground===false||document.visibilityState==="visible")});}});
  ReaderPageIndex.observeLayout(({bottom,edge,top})=>{
    host.style.setProperty("--reader-bottom",bottom+"px");
    host.style.setProperty("--reader-menu-room",Math.max(44,edge-top-host.getBoundingClientRect().height-12)+"px");
  });
  mount();
};
