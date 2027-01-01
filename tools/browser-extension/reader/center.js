/* global ReaderClient, ReaderLocalArchive, ReaderProgress, ReaderBatch, READER_ORIGIN */
(() => {
  const $=id=>document.getElementById(id),zh=navigator.language.startsWith("zh"),L=(c,e)=>zh?c:e;
  const storage=ReaderStore.local,uuid=v=>typeof v==="string"&&/^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i.test(v);
  const el=(tag,copy,cls)=>{const n=document.createElement(tag);if(copy!=null)n.textContent=copy;if(cls)n.className=cls;return n;};
  const btn=(copy,fn)=>{const b=el("button",copy);b.onclick=()=>work(fn);return b;};
  const text=(id,c,e)=>$(id).textContent=L(c,e);
  let tasksOpen=false,choosingSource=true,sourceStarting=true,lookupCap=false,source=null,chosen=new Set(),page=0,selectionModel,device=null,projects=[],plan=null,running=false,stop=false,reading=false,readVersion=0,ownerChanged=false;
  let pairTimer,taskTimer,sourceDirName,mappings={},mappingScope="",bindingRun=0,targetRun=0,taskPage=0;
  let targetsReady=false,webProject=false,projectManagement=false,bindingDetails=false,mappingRevision=0,submitting=false,offlineTargets=false,managingProjects=false;
  const temporary=e=>e?.message==="reader-offline"||["TypeError","TimeoutError"].includes(e?.name)||[408,429,500,502,503,504].includes(e?.status);
  let authorizedQueue=null,recoveryTimer,recoveryDelay=5000;const attemptedHere=new Set();
  function clearRecovery(){clearTimeout(recoveryTimer);recoveryTimer=null;}
  const projectDrafts=new Map();
  const submitted=new Map();
  const sourceBindings=new Map(); // live lookup evidence, never an append authorization
  const bindingProofs=new Map();
  const unnamedGroups=new Map();
  let aliasNames={},aliasEdit=null,nameTimer,nameRequest=0,nextOwnerCheck=0;
  let activeGroup="",projectPage=0,collapsed=false,sourceRun=0,refreshing=false,sourceBlocked=false,selectedOnly=false;
  const projectNodes=new Map(),wide=matchMedia("(min-width:601px)");
  const root=globalThis.ReaderStaging?.root()??navigator.storage.getDirectory();
  const frame=globalThis.ReaderFrameContext,embedded=frame?.view==="import"&&Number.isSafeInteger(frame.tab)&&frame.tab>=0;
  const stagingRequested=!embedded&&globalThis.location?.hash==="#storage";
  if(stagingRequested)history.replaceState(null,"",location.pathname);
  async function stagingDialog(){
    if(embedded)return chrome.tabs.create({url:chrome.runtime.getURL("center.html#storage")});
    const dlg=$("staging-dialog"),pick=$("staging-pick"),reset=$("staging-reset"),status=$("staging-current"),error=$("staging-error");
    const owner=await current();
    text("staging-heading","导入暂存位置","Import staging location");
    text("staging-close","关闭","Close");
    text("staging-pick","选择本机文件夹","Choose local folder");
    text("staging-reset","改用浏览器","Use browser storage");
    text("staging-note","新导入会在所选文件夹加密暂存。上传确认或取消后清理，暂停时保留以便续传。无痕窗口全部关闭后无法续传，磁盘上可能留下加密文件。请勿选择共享或同步目录。",
      "New imports use encrypted temporary files in the chosen folder. Confirmed or cancelled uploads are cleared. Paused uploads stay resumable. Closing all private windows ends private transfers and may leave encrypted files on disk. Avoid shared and synced folders.");
    error.textContent="";status.textContent="";reset.hidden=true;pick.disabled=true;
    $("staging-close").onclick=()=>dlg.close();
    if(!dlg.open)dlg.showModal();
    if(!owner){status.textContent=L("请先连接 Reader。","Connect to Reader first.");return;}
    const refresh=async()=>{
      const selected=await ReaderStaging.chosen(owner.id);
      status.textContent=selected?L("本机文件夹 · ","Local folder · ")+selected.name:
        L("当前使用浏览器临时空间。","Currently using browser storage.");
      reset.hidden=!selected;
      if(typeof globalThis.showDirectoryPicker!=="function")
        error.textContent=L("当前浏览器不支持选择文件夹。","This browser cannot choose a local folder.");
      pick.disabled=typeof globalThis.showDirectoryPicker!=="function";
      reset.disabled=false;
    };
    const change=async useFolder=>{
      pick.disabled=reset.disabled=true;error.textContent="";
      try{
        const folder=useFolder?await showDirectoryPicker({mode:"readwrite"}):null;
        if(!dlg.open||(await current())?.id!==owner.id)throw Error("owner-changed");
        await ReaderStaging.choose(owner.id,folder);
        error.textContent=L("已更改。可返回原对话或队列重试。","Changed. You can retry from the conversation or queue.");
      }catch(e){
        if(e.name!=="AbortError")error.textContent=e.message==="owner-changed"?errors["owner-changed"]:
          L("无法更改位置。请检查文件夹权限或重新选择。","Could not change location. Check folder access or choose another folder.");
      }finally{
        await refresh();
        if(dlg.open&&!dlg.contains(document.activeElement))(pick.disabled?$("staging-close"):pick).focus();
      }
    };
    pick.onclick=()=>work(()=>change(true));reset.onclick=()=>work(()=>change(false));
    await refresh();
  }
  if(globalThis.ReaderStaging){
    text("staging-location","暂存位置","Staging location");
    $("staging-location").hidden=false;
    $("staging-location").onclick=()=>work(stagingDialog);
  }
  const tabHint=embedded?frame.tab:Number(new URLSearchParams(location.search).get("tab")||-1);
  if(embedded){
    document.documentElement.dataset.readerFrame="import";
    document.querySelector(".center-head").hidden=true;
  }
  ChatExportI18n.setLocale("en");document.documentElement.lang=zh?"zh-CN":"en";
  const labels={
    heading:["导入","Import"],"library-link":["资料库","Library"],"source-loading":["正在读取对话…","Loading conversations…"],
    "source-heading":["从哪里导入？","Where are your conversations?"],"web-heading":["ChatGPT 网页","ChatGPT webpage"],
    "web-note":["显示所选标签页中已发现的对话。","Shows conversations discovered in the selected tab."],
    "web-source":["选择 ChatGPT 标签页","Choose ChatGPT tab"],"archive-heading":["官方导出包","Official data export"],
    "archive-note":["在本机读取，确认后发送勾选的内容。","Read locally. Confirm which conversations and files to send."],
    "file-copy":["选择 ZIP 或 conversations.json","Choose ZIP or conversations.json"],
    "selection-heading":["选择要保存的对话","Choose conversations to save"],"group-label":["ChatGPT 来源项目","ChatGPT source project"],
    "refresh-source":["刷新来源","Refresh source"],
    "project-query-label":["查找来源项目","Find source project"],"project-prev":["上一页项目","Previous projects"],"project-next":["下一页项目","Next projects"],
    "saved-state-note":["Reader 保存状态未核对","Reader saved state not checked."],
    "source-more":["下一页","Next page"],"back-source":["重新选择来源","Choose another source"],
    "target-heading":["确认 Reader 保存位置","Confirm Reader destination"],"mode-label":["项目对应方式","Project mapping"],
    "include-files-label":["正文及可取得的附件原文件","Messages and available original files"],
    "new-project":["管理项目","Manage projects"],"reload-projects":["刷新项目","Refresh projects"],
    "append-policy":["已有相同内容会跳过。只有验证共同前缀后才在末尾追加；分支变化、缺件、原文修改或实时分享需单独核对，不覆盖原件。","Identical content is skipped. Only a verified common prefix permits append-only updates. Branch changes, missing files, modified originals and live shares need review; originals are not overwritten."],
    "tasks-heading":["导入任务","Import tasks"],
    "pause-queue":["暂停后续读取","Pause next conversations"],"continue-queue":["继续队列","Resume queue"],"retry-failed":["仅重试未完成项","Retry incomplete items"],
    "cancel-pending":["取消尚未发送的项","Cancel unsubmitted items"],"new-import":["新的导入","New import"],
    "resume-heading":["有保留的导入计划","Retained import plan"],"resume-plan":["查看并继续","View and resume"],"forget-plan":["结束此计划","End this plan"],
    "resume-note":["已接收的任务仍由 Reader 处理；未发送的选择和目标已保留。","Reader continues accepted tasks. Unsent selections and destinations are retained."],
    "resume-file-copy":["重新选择同一导出包","Choose the same export again"],"pair-start":["连接 Reader","Connect to Reader"],
    "restore-web":["重新核实原 ChatGPT 工作区","Recheck original ChatGPT workspace"],
    "pair-help":["在 Reader → 账号安全 → 浏览器插件中输入短码，核对账号和权限。10 分钟有效。","Enter this code in Reader → Account security → Browser extensions and review the account and permissions. Expires in 10 minutes."],
    "pair-reader":["打开 Reader 授权页","Open Reader authorization"],"pair-cancel":["取消配对","Cancel pairing"]
  };
  for(const [id,[c,e]] of Object.entries(labels))text(id,c,e);
  $("source-prev").textContent=L("上一页","Previous page");
  $("source-rows").setAttribute("aria-label",L("来源对话","Source conversations"));
  $("task-filter").setAttribute("aria-label",L("任务状态","Task state"));
  text("tasks-toggle","查看任务","Tasks");text("clear-map","忘记保存位置","Forget destinations");
  $("clear-map").title=L("仅清除此来源记住的保存位置，不移动已保存的对话。","Forget this source’s saved destinations. Saved conversations will not move.");
  text("tasks-close","关闭","Close");
  $("tasks-close").onclick=()=>$("tasks-dialog").close();
  $("tasks-dialog").onclose=()=>{tasksOpen=false;updateWorkspace();if(!$("tasks-toggle").hidden)$("tasks-toggle").focus({preventScroll:true});};
  text("destination-title","保存位置","Save to");text("destination-close","收起","Close");
  $("chat-query").placeholder=L("搜索对话…","Find conversations…");$("chat-query").setAttribute("aria-label",$("chat-query").placeholder);
  $("project-query").placeholder=L("查找来源项目…","Find source project…");
  ReaderClient.trust.then(()=>{$("pair-reader").href=READER_ORIGIN+"/extension/devices";}).catch(()=>{});
  text("project-manager-back","返回","Back");
  $("library-link").onclick=()=>embedded?work(async()=>{
    const r=await chrome.runtime.sendMessage({kind:"frame-view",view:"library"});
    if(!r?.ok)throw Error("source-changed");
  }):chrome.tabs.create({url:chrome.runtime.getURL("panel.html")});
  $("target-mode").replaceChildren(new Option(L("统一保存","One destination"),"one"),new Option(L("分别选择","Per project"),"groups"));
  const errors={
    "reader-offline":L("选择已保留，连接 Reader 后可继续。","Your selection is queued. Resume when Reader is available."),
    "archive-format":L("导出包损坏或含不安全的归档条目，未发送。","The archive is damaged or contains unsafe members. Nothing was sent."),
    "source-format":L("不能确认导出包的对话身份或分支。未发送不确定的内容。","Conversation identities or branches could not be verified. Uncertain content was not sent."),
    "conversation-file":L("包中需要有唯一的 conversations.json。","The export must contain exactly one conversations.json."),
    "storage-full":L("本机暂存空间不足。可更换暂存位置再试，原文件和已完成的任务不受影响。","Local temporary storage is full. Change the staging location and retry. Your source file and completed tasks are unchanged."),
    "staging-folder":L("暂存文件夹不可用。请重新授权原文件夹，或更换暂存位置后重新读取。","Staging folder unavailable. Restore access or choose another location and read the source again."),
    "owner-changed":L("Reader 账号已改变，队列已暂停。请核对连接后重新选择。","Reader account changed. The queue is paused; reconnect and review your selection."),
    "source-changed":L("来源账号、工作区或文件已改变。保留原计划，不继续发送。","The source account, workspace or file changed. The original plan is retained; sending is paused."),
    "source-needed":L("重新选择同一来源后才能读取下一条。已被 Reader 接收的任务仍会继续。","Reattach the same source to read the next conversation. Reader continues accepted tasks."),
    "upgrade-required":L("此 Reader 尚不支持分段导入，请先更新 Reader。不会改用旧的不可靠上传方式。","Update Reader to use resumable imports. This client will not fall back to an unreliable upload path."),
    "queue-open":L("另一个导入中心正在处理此队列。","Another import center is processing this queue."),
    "plan-retained":L("所选对话已在原任务中。可在「查看任务」继续。","These conversations are already in the original task. Open Tasks to continue."),
    "original-settled":L("原计划已结束，可在资料库的「最近任务」查看结果。","The original plan has ended. See Recent tasks in the library."),
    "scope-unverified":L("无法核实网页的账号与工作区。可查看已发现的目录，但不能开始批量读取；请使用官方导出包。","The webpage account and workspace could not be verified. Discovered entries can be viewed but not batch-read. Use an official export.")
    ,"source-busy":L("此来源已有保存任务。请先处理原任务。","This source has an existing save task. Resolve it first.")
    ,"source-unavailable":L("无法读取所选 ChatGPT 页面。请保留已登录的原标签页并重试。","The selected ChatGPT page could not be read. Keep its signed-in tab open and retry.")
    ,"review-changed":L("状态已改变，请重新核对。","State changed. Review again.")
    ,"background-unavailable":L("后台暂不可用，请重试。","Background unavailable. Retry.")
    ,"operation-unconfirmed":L("未确认操作，请保留原任务并检查收据。","Operation unconfirmed. Keep the original task and check its receipt.")
    ,"unfinished-imports":L("先在任务页处理已接收、待核对或可恢复的上传。","Resolve accepted, review or resumable uploads in the task view first.")
    ,"pending-items":L("请先处理或取消未完成项；已接收的任务不能在这里取消。","Resolve or cancel pending items first. Accepted tasks cannot be cancelled here.")
  };
  function failure(e){$("error").textContent=(Object.hasOwn(errors,e.message)?errors[e.message]:"")||(
    e.name==="QuotaExceededError"?errors["storage-full"]:e.status===401?L("Reader 授权已失效，请重新连接。","Reader authorization expired. Reconnect."):
      e.status===403?L("没有此操作权限。","This action is not allowed."):
      ReaderProgress.sourceReason(e.code,zh)||L("操作未完成，原选择和任务已保留。","Not completed. Selections and tasks are retained."));
    if(globalThis.ReaderStaging&&(e.name==="QuotaExceededError"||["storage-full","staging-folder"].includes(e.message)))
      $("error").append(btn(L("暂存位置","Staging location"),stagingDialog));
  }
  async function work(fn){$("error").textContent="";try{await fn();}catch(e){if(!closed&&globalThis.document&&e.name!=="AbortError")failure(e);}}
  const display=ReaderProgress.throttle(p=>$("activity").textContent=ReaderProgress.describe(p,zh));
  const canTarget=()=>!!selectionModel&&!refreshing&&!sourceBlocked&&!reading&&chosen.size>0&&!(source?.kind==="web"&&!source.scope);
  let rowEpoch=0,taskEpoch=0,activeRun=null,closed=false,selectionView="";
  const heldDirs=new Map(),catalogueLeases=new Map(),cataloguePrefix="reader-catalogue-";
  // pagehide is best effort. A Web Lock survives for the lifetime of the
  // selected source and its active readers, but not a renderer crash.
  async function sweepCatalogues(){
    const fs=await root;
    for await(const [name,entry] of fs){
      if(entry.kind!=="directory"||!name.startsWith(cataloguePrefix)||!uuid(name.slice(cataloguePrefix.length)))continue;
      await navigator.locks.request(name,{ifAvailable:true},async lock=>{
        if(!lock)return;
        for await(const [file,handle] of entry)
          if(handle.kind!=="file"||!["catalogue.json","project-names.json"].includes(file))return;
        await fs.removeEntry(name,{recursive:true});
      }).catch(()=>{}); // A later opening can retry a busy or missing file.
    }
  }
  const swept=sweepCatalogues().catch(()=>{});
  async function openCatalogue(name){
    await swept;
    await new Promise((resolve,reject)=>{
      navigator.locks.request(name,()=>new Promise(release=>{
        catalogueLeases.set(name,release);resolve();
      })).catch(reject);
    });
    return (await root).getDirectoryHandle(name,{create:true,device:(await current())?.id});
  }
  async function releaseDir(name){
    if(!catalogueLeases.has(name)||heldDirs.get(name)||sourceDirName===name)return;
    const release=catalogueLeases.get(name);catalogueLeases.delete(name);
    try{await (await root).removeEntry(name,{recursive:true}).catch(()=>{});}
    finally{release();}
  }
  let rowsTimer;
  function queueRows(){if(!rowsTimer)rowsTimer=setTimeout(()=>{rowsTimer=null;if(!closed&&globalThis.document)void patchRows();},80);}
  async function patchRows(){
    const epoch=++rowEpoch,input=source;if(!input||!selectionModel)return;
    const snapshot=await storage.get(["device","batchPlan","batchBacklog","jobs"]);
    if(!globalThis.document||closed||epoch!==rowEpoch||!selectionModel||source!==input)return;
    const rows=new Map(),jobs=snapshot.jobs||[],byKey=new Map(jobs.filter(j=>j.device===snapshot.device?.id).map(j=>[j.key,j]));
    for(const p of ReaderBatch.plans(snapshot))if(ReaderBatch.owned(p,snapshot.device,READER_ORIGIN)&&p.source.kind===input.kind&&p.source.scope===input.scope)
      for(const i of p.items)if(!rows.has(i.id)&&!i.transferredTo)rows.set(i.id,{i,p});
    for(const li of $("source-rows").children){
      const {i,p}=rows.get(li.dataset.id)||{},n=li.querySelector(".row-progress"),actions=li.querySelector(".row-actions");if(!n||!actions)continue;
      const j=i&&ReaderProgress.effectiveJob(byKey.get(ReaderBatch.jobKey(i)),jobs),t=i?stateCopy(j,i):"";
      if(n.textContent!==t)n.textContent=t;
      n.hidden=!t;
      // Do not detach focused controls on unrelated progress updates.
      const signature=i&&!i.skipped&&!i.cancelled&&(i.conflictKey||j?.review&&!j.active)?
        JSON.stringify([p.id,i.key,i.keptKey,i.conflictKey,j?.review,j?.approval,j?.blockedReceipt]):"";
      if((actions.dataset.signature||"")===signature)continue;
      const focus=actions.contains(document.activeElement)?document.activeElement.dataset.action:null;
      actions.replaceChildren();if(signature)rowDecisions(actions,i,j,p);actions.dataset.signature=signature;actions.hidden=!actions.childElementCount;
      if(focus)(actions.querySelector(`[data-action="${focus}"]`)||li.querySelector("input"))?.focus({preventScroll:true});
    }
  }
  function updateWorkspace(){
    $("source-loading").hidden=!sourceStarting||!!selectionModel;
    $("source-step").hidden=sourceStarting||!!source&&!choosingSource;
    $("selection-step").hidden=!selectionModel;$("target-step").hidden=!selectionModel||!chosen.size||!device||source?.kind==="web"&&!source.scope;
    $("tasks-step").hidden=!tasksOpen;$("tasks-toggle").hidden=!plan;
    $("tasks-toggle").setAttribute("aria-expanded",String(tasksOpen));
    if(tasksOpen&&!$("tasks-dialog").open)$("tasks-dialog").showModal();
    else if(!tasksOpen&&$("tasks-dialog").open)$("tasks-dialog").close();
    $("source-tools").hidden=$("selected-count").hidden=!selectionModel;
    if($("target-step").hidden)setDestinations(false);
    $("activity").hidden=!reading&&!tasksOpen;
  }
  $("tasks-toggle").onclick=()=>work(async()=>{
    tasksOpen=!tasksOpen;updateWorkspace();if(!tasksOpen)return;
    // A second tab may have adopted these same receipts. Show the plan whose
    // outcomes are already on the visible rows, not this tab's stale plan.
    if(source&&selectionModel){
      const snapshot=await storage.get(["device","batchPlan","batchBacklog"]);
      const visible=new Set([...$("source-rows").children].map(n=>n.dataset.id));
      const match=ReaderBatch.plans(snapshot).find(p=>ReaderBatch.owned(p,snapshot.device,READER_ORIGIN)&&
        p.source.kind===source.kind&&p.source.scope===source.scope&&p.items.some(i=>!i.transferredTo&&visible.has(i.id)));
      if(match)plan=match;
    }
    await resumeBox();await renderTasks();void observeTasks();
  });
  function returnToSelection(){updateWorkspace();void patchRows();}
  function groupName(g){
    // Presentation only: unknown provenance remains a separate internal group.
    if(g==="unknown")return L("项目待确认","Project unconfirmed");
    if(g==="unclassified")return L("未分类","Unclassified");
    const name=projectLabel(g);
    if(name)return name;
    if(!unnamedGroups.has(g))unnamedGroups.set(g,unnamedGroups.size+1);
    const n=unnamedGroups.get(g);
    return L(`名称未知的项目 ${n}`,`Unnamed project ${n}`);
  }
  function projectLabel(g){
    return ReaderRoutes.projectName(source?.groups?.[g],g.slice(8))||ReaderRoutes.projectName(aliasNames[g],g.slice(8));
  }
  function aliasKey(s){return s?.scope?"reader-project-alias:"+READER_ORIGIN+":"+s.kind+":"+s.scope:null;}
  function patchLabels(){
    if(!source||!selectionModel)return;
    for(const [g,n] of projectNodes){
      if(!g)continue;
      const next=groupName(g);if(n.name!==next){n.name=next;n.label.textContent=next;}
      const resolved=!!ReaderRoutes.projectName(source.groups?.[g],g.slice(8));
      if(n.alias){n.alias.hidden=resolved;n.alias.setAttribute("aria-label",L(`为${n.name}设置本地别名`,`Set local alias for ${n.name}`));}
    }
    for(const n of $("source-rows").querySelectorAll("[data-source-label]")){
      const next=groupName(n.dataset.sourceLabel);if(n.textContent!==next)n.textContent=next;
    }
    for(const line of $("target-mappings").children){
      const g=line.dataset.group;
      if(!ReaderRoutes.groupKey(g))continue;
      const name=projectLabel(g);
      line.updateSource(groupName(g),name,name?"":line.sourceSample);
    }
    if($("project-query").value.trim()){
      const scroll=$("project-groups").scrollTop,rowsTop=$("source-rows").scrollTop,focused=document.activeElement,group=focused?.closest("li[data-group]")?.dataset.group;
      const inProjects=$("project-groups").contains(focused);
      projectList(true);$("project-groups").scrollTop=scroll;$("source-rows").scrollTop=rowsTop;
      if(inProjects&&document.activeElement!==focused){
        (focused.isConnected&&!focused.hidden?focused:projectNodes.get(group)?.button||$("project-query")).focus({preventScroll:true});
      }
    }
    counts(false);
  }
  function editAlias(group){
    const dialog=$("project-alias"),field=$("alias-name");
    aliasEdit={source,group};field.value=aliasNames[group]||"";field.setCustomValidity("");
    if(!dialog.open)dialog.showModal();field.focus();
  }
  $("alias-label").textContent=L("本地项目别名","Local project alias");
  $("alias-save").textContent=L("保存","Save");$("alias-cancel").textContent=L("取消","Cancel");
  $("alias-cancel").onclick=()=>$("project-alias").close();
  $("alias-name").oninput=e=>e.target.setCustomValidity("");
  $("alias-form").onsubmit=e=>{
    e.preventDefault();const edit=aliasEdit,field=$("alias-name"),value=field.value.trim();
    if(edit?.source!==source)return;
    if(value&&!ReaderRoutes.projectName(value,edit.group.slice(8))){field.setCustomValidity(L("请输入项目名称","Enter a project name"));field.reportValidity();return;}
    void work(async()=>{
      const key=aliasKey(edit.source);
      if(key)await navigator.locks.request(key,async()=>{
        const existing=(await storage.get(key))[key]||{};
        if(edit.source!==source)return;
        if(value)existing[edit.group]=value;else delete existing[edit.group];
        await storage.set({[key]:existing});
      });
      if(source!==edit.source)return;
      if(value)aliasNames[edit.group]=value;else delete aliasNames[edit.group];
      $("project-alias").close();patchLabels();
    });
  };
  function scheduleNames(ms=2200){
    clearTimeout(nameTimer);
    if(source?.kind==="web"&&source.scope&&selectionModel&&!sourceBlocked)
      nameTimer=setTimeout(()=>void updateNames(),ms);
  }
  async function updateNames(){
    const selected=source,token=++nameRequest;
    if(!selected?.catalog||!selected.scope||document.visibilityState==="hidden"){scheduleNames();return;}
    try{
      const missing=selected.rows.find(r=>selected.evidence?.[r.group]?.source==="missing")?.group;
      const recheck=Date.now()>=nextOwnerCheck;
      const result=await chrome.runtime.sendMessage({kind:"batch-project-names",catalog:selected.catalog,revision:selected.namesRevision,missing,recheck});
      if(selected!==source||token!==nameRequest||!selectionModel)return;
      if(result?.error==="source-changed"){
        sourceBlocked=true;targetsReady=false;$("confirm-import").disabled=true;counts();failure(Error("source-changed"));return;
      }
      if(recheck)nextOwnerCheck=Date.now()+60000;
      if(result?.catalog===selected.catalog&&result.scope===selected.scope&&result.groups){
        const different=JSON.stringify(selected.groups)!==JSON.stringify(result.groups);
        Object.assign(selected,{groups:result.groups,evidence:result.evidence,observed:result.observed,namesRevision:result.namesRevision});
        if(different)patchLabels();
      }
    }catch{/* An inactive source tab can become available again. */}
    finally{if(token===nameRequest)scheduleNames();}
  }
  globalThis.ReaderProjectReport=()=>{
    if(!source)return null;
    const groups=[...new Set(source.rows.map(r=>r.group).filter(ReaderRoutes.groupKey))];
    return {kind:source.kind,complete:source.complete===true,verifiedScope:!!source.scope,projects:groups.map((g,i)=>{
      const sourceName=ReaderRoutes.projectName(source.groups?.[g],g.slice(8)),view=projectNodes.get(g)?.label;
      return {n:i+1,selectedFilter:g===activeGroup,observed:source.observed?.[g]?.source||source.evidence?.[g]?.source||"missing",
        resolved:source.evidence?.[g]?.source||"missing",named:!!sourceName,localAlias:!sourceName&&!!aliasNames[g],
        labelAgrees:view&&selectionModel?view.textContent===groupName(g):null};
    })};
  };
  const selectionOptions=()=>({group:activeGroup,page,selectedOnly,query:$("chat-query").value});
  function filterInput(id,apply){
    const input=$(id);let composing=false;
    input.addEventListener("compositionstart",()=>{composing=true;});
    input.addEventListener("compositionend",()=>{composing=false;apply();});
    input.oninput=e=>{if(!composing&&!e?.isComposing)apply();};
  }
  filterInput("chat-query",()=>{page=0;if(selectionModel)selection();});
  function projectLayout(){
    const pane=$("conversation-pane"),review=selectedOnly,key=review?"":activeGroup;
    const anchor=projectNodes.get(key)||projectNodes.get(""),focused=document.activeElement;
    const parent=wide.matches?document.querySelector(".catalogue-layout"):anchor?.li;
    if(parent&&pane.parentElement!==parent)parent.append(pane);
    pane.hidden=!wide.matches&&collapsed&&!review;
    for(const [group,n] of projectNodes){
      const active=group===key;
      n.button.setAttribute("aria-current",String(active));
      if(wide.matches)n.button.removeAttribute("aria-expanded");
      else n.button.setAttribute("aria-expanded",String(active&&!pane.hidden));
    }
    if(focused&&pane.contains(focused)&&!pane.hidden)focused.focus({preventScroll:true});
    document.querySelector(".catalogue-layout").dataset.wide=String(wide.matches);
  }
  function chooseGroup(group,toggle=false){
    const same=group===activeGroup&&!selectedOnly;
    collapsed=toggle&&!wide.matches&&same?!collapsed:false;activeGroup=group;
    if(!same)page=0;
    selectedOnly=false;$("source-group").disabled=false;
    selection(); // no checkbox or source-read side effects
  }
  function projectList(namesOnly=false){
    // Both columns and compact accordions reuse one pane; never clone its rows.
    const pane=$("conversation-pane"),parent=$("project-groups"),layout=document.querySelector(".catalogue-layout");
    if(!namesOnly){layout.append(pane);projectNodes.clear();parent.replaceChildren();}
    const summary=selectionModel.summary(),v=selectionModel.groups({page:projectPage,query:$("project-query").value});
    projectPage=v.page;
    const entries=[{id:"",name:L("全部已发现对话","All discovered conversations"),knownCount:summary.knownCount,selectedCount:summary.selectedCount},...v.groups];
    // A rename can fall outside the typed query. Keep the user's open compact
    // row until they change the filter; never show its conversations under "All".
    const offPage=activeGroup&&!entries.some(g=>g.id===activeGroup)&&summary.groups.find(g=>g.id===activeGroup);
    if(namesOnly&&!wide.matches&&!selectedOnly&&offPage)entries.push(offPage);
    if(namesOnly){
      const keep=new Set(entries.map(g=>g.id));
      for(const [key,n] of projectNodes)if(!keep.has(key)){
        if(n.li.contains(pane))layout.append(pane);n.li.remove();projectNodes.delete(key);
      }
    }
    const createRow=g=>{
      const li=el("li"),line=el("div",null,"project-line"),button=el("button"),check=document.createElement("input");
      li.dataset.group=button.dataset.group=g.id;button.type="button";button.setAttribute("aria-controls","conversation-pane");check.type="checkbox";
      const name=el("span",g.name,"project-name"),count=el("span",null,"project-count");button.append(name,count);
      button.onclick=()=>chooseGroup(g.id,true);
      check.onchange=()=>work(()=>{selectionModel.apply(selectionModel.snapshot("filtered",{group:g.id}),{selected:check.checked});selection();});
      const target=el("label",null,"project-select");target.append(check);
      let alias;
      if(ReaderRoutes.groupKey(g.id)){
        alias=el("button",L("别名","Alias"),"edit-alias");alias.type="button";alias.onclick=()=>editAlias(g.id);
        alias.setAttribute("aria-label",L(`为${g.name}设置本地别名`,`Set local alias for ${g.name}`));
        alias.hidden=!!ReaderRoutes.projectName(source.groups?.[g.id],g.id.slice(8));line.append(button,alias,target);
      }else line.append(button,target);
      li.append(line);projectNodes.set(g.id,{li,button,check,count,label:name,alias,name:g.name});return li;
    };
    let next=parent.firstElementChild;
    for(const g of entries){
      const li=projectNodes.get(g.id)?.li||createRow(g);
      if(li!==next)parent.insertBefore(li,next);
      next=li.nextElementSibling;
    }
    // The compact select is a shortcut for this project page, not an unbounded
    // second copy of a large directory. The active off-page choice remains named.
    const choices=[...entries];
    if(offPage&&!choices.includes(offPage))choices.push(offPage);
    $("source-group").replaceChildren(...choices.map(g=>new Option(g.name,g.id)));$("source-group").value=activeGroup;
    $("project-prev").disabled=!v.hasPrevious;$("project-next").disabled=!v.hasNext;
    $("project-prev").parentElement.hidden=v.pages<2;
    $("project-page-status").textContent=L(`${v.total?projectPage+1:0} / ${v.pages}`,`${v.total?projectPage+1:0} / ${v.pages}`);
    projectLayout();
  }
  function selection(){
    const options=selectionOptions(),v=selectionModel.view(options.selectedOnly?{...options,group:""}:options);
    $("source-group").value=options.selectedOnly?"":activeGroup;
    page=v.page;
    const view=JSON.stringify([source.kind,source.scope,options.group,options.query,options.selectedOnly,page]);
    const changedView=view!==selectionView;selectionView=view;
    $("source-rows").replaceChildren(...v.rows.map(row=>{
      const li=el("li"),label=el("label"),check=document.createElement("input"),copy=el("span",null,"item-copy");check.type="checkbox";check.checked=chosen.has(row.id);
      li.dataset.id=row.id;
      check.onchange=()=>{
        const index=v.rows.indexOf(row),focused=document.activeElement===check;
        selectionModel.set(row.id,check.checked);if(!check.checked)submitted.delete(row.id);
        if(options.selectedOnly){selection();if(focused){const next=$("source-rows").querySelectorAll("input");
          (next[Math.min(index,next.length-1)]||$("selected-count")).focus({preventScroll:true});}}
        else counts();
      };
      const updated=Number.isFinite(row.update_time)?new Date(row.update_time*1000):row.updatedAt?new Date(row.updatedAt):null;
      const group=el("span",groupName(row.group));group.dataset.sourceLabel=row.group;
      const metadata=[];
      if(sourceBindings.get(row.id))metadata.push(L("增量更新","Update existing"));
      if(updated&&!isNaN(+updated))metadata.push(updated.toLocaleDateString());
      if(Number.isSafeInteger(row.attachmentCount)&&row.attachmentCount>=0)metadata.push(L(`附件 ${row.attachmentCount}`,`${row.attachmentCount} files`));
      const meta=el("span",null,"meta");meta.append(group,...(metadata.length?[" · "+metadata.join(" · ")]:[]));
      copy.append(el("span",row.title,"title"),meta);label.append(check,copy);
      const side=el("div",null,"row-outcome"),progress=el("span",null,"row-progress"),actions=el("div",null,"row-actions");
      progress.hidden=actions.hidden=true;side.append(progress,actions);li.append(label,side);return li;
    }));
    if(changedView)$("source-rows").scrollTop=0;
    $("source-more").hidden=$("source-prev").hidden=v.pages<2;$("source-more").disabled=!v.hasNext;$("source-prev").disabled=!v.hasPrevious;
    $("source-page-status").textContent=L(`${v.from}–${v.to} / ${v.total} 条`,`${v.from}–${v.to} of ${v.total}`);
    $("group-label").textContent=source.kind==="web"?L("来源项目 · 部分目录","Source projects · partial directory"):L("导出包项目","Export projects");
    $("selection-empty").hidden=!!v.total;$("selection-empty").textContent=options.selectedOnly?L("尚未勾选对话。","No conversations selected."):L("此范围没有匹配的已发现对话。","No discovered conversations match this scope.");
    counts();projectLayout();void patchRows();
  }
  function counts(drawMappings=true){
    const summary=selectionModel.summary();
    $("selected-count").textContent=L(`已选 ${chosen.size} 条`,`${chosen.size} selected`);
    $("selected-count").setAttribute("aria-pressed",String(selectedOnly));
    $("selected-count").setAttribute("aria-label",L(`已选 ${chosen.size} 条，${selectedOnly?"返回全部目录":"查看已选"}`,`${chosen.size} selected; ${selectedOnly?"show all discovered":"review selection"}`));
    const checked=sourceBindings.size,existing=[...sourceBindings.values()].filter(Boolean).length;
    $("saved-state-note").hidden=!checked;$("saved-state-note").textContent=checked?L(`已核对 ${checked} 条 · ${existing} 条可检查增量更新`,`${checked} checked · ${existing} available for update checks`):
      L("Reader 保存状态未核对","Reader saved state not checked.");
    updateWorkspace();if(drawMappings&&targetsReady&&source&&chosen.size)renderTargets();
    const byID=new Map(summary.groups.map(g=>[g.id,g]));byID.set("",{knownCount:summary.knownCount,selectedCount:summary.selectedCount});
    for(const [id,n] of projectNodes){const g=byID.get(id);n.count.textContent=`${g.selectedCount}/${g.knownCount}`;
      n.check.checked=g.knownCount>0&&g.knownCount===g.selectedCount;n.check.indeterminate=g.selectedCount>0&&g.selectedCount<g.knownCount;
      n.check.setAttribute("aria-label",L(`选择${n.name}中已发现的 ${g.knownCount} 条`,`Select ${g.knownCount} discovered in ${n.name}`));}
    for(const o of $("source-group").options){const g=byID.get(o.value);if(g)o.textContent=`${o.value?groupName(o.value):L("全部来源项目","All source projects")} (${g.selectedCount}/${g.knownCount})`;}
  }
  function catalogue(){
    sourceBindings.clear();bindingProofs.clear();submitted.clear();
    aliasNames={};aliasEdit=null;if($("project-alias").open)$("project-alias").close();
    const key=aliasKey(source),snapshot=source;
    if(key)void storage.get(key).then(saved=>{if(source===snapshot&&saved[key]){aliasNames=saved[key];patchLabels();}}).catch(()=>{});
    nextOwnerCheck=Date.now()+60000;
    unnamedGroups.clear();
    chosen.clear();page=projectPage=0;collapsed=sourceBlocked=selectedOnly=false;activeGroup="";$("project-query").value=$("chat-query").value="";
    $("refresh-status").textContent="";
    $("refresh-source").hidden=source.kind!=="web";
    $("source-group").disabled=false;
    selectionModel=ReaderCenterSelection.create({source,chosen,groupName});
    const groups=selectionModel.summary().groups.map(g=>g.id);
    const validHint=source.kind==="web"&&source.scope&&source.hint&&groups.includes(source.hint);
    if(validHint){activeGroup=source.hint;projectPage=Math.floor(groups.indexOf(activeGroup)/ReaderCenterSelection.PAGE_SIZE);}
    choosingSource=false;targetsReady=false;projectList();updateWorkspace();selection();void work(()=>targets());scheduleNames(350);
  }
  async function clearSource(){
    sourceBindings.clear();bindingProofs.clear();submitted.clear();
    nameRequest++;clearTimeout(nameTimer);aliasNames={};
    readVersion++;sourceRun++;bindingRun++;targetRun++;source=null;selectionModel=null;chosen.clear();mappings={};mappingScope="";
    refreshing=sourceBlocked=false;$("refresh-source").disabled=false;
    if($("bindings-status"))$("bindings-status").textContent="";
    if(sourceDirName){const key=sourceDirName;sourceDirName=null;await releaseDir(key);}
  }
  async function pick(file,resume=false){
    if(!file||reading)return;reading=true;sourceRun++;const existing=plan;
    const version=++readVersion,check=()=>{if(version!==readVersion)throw new DOMException("Cancelled","AbortError");};
    $("source-file").disabled=$("resume-file").disabled=true;
    const name=cataloguePrefix+crypto.randomUUID();
    try{
      const dir=await openCatalogue(name);check();
      const parsed=await ReaderLocalArchive.open(file,dir,check,display.update);check();
      if(resume&&(!existing||existing.source.kind!=="archive"||existing.source.scope!==parsed.digest))throw Error("source-changed");
      const next={...parsed,kind:"archive",scope:parsed.digest};
      // Validate the new catalogue before releasing the draft's OPFS directory.
      if(!resume)ReaderCenterSelection.create({source:next});
      const previous=sourceDirName;
      sourceDirName=name;source=next;mappings={};mappingScope="";
      if(resume){$("source-needed").hidden=$("resume-file-label").hidden=true;$("activity").textContent=L("已核实原导出包，可继续。","Original export verified. Ready to resume.");}
      else catalogue();
      if(previous)await releaseDir(previous);
    }catch(e){await releaseDir(name);throw e;}
    finally{reading=false;$("source-file").disabled=$("resume-file").disabled=false;display.flush();if(selectionModel)counts();else updateWorkspace();}
  }
  $("source-file").onchange=()=>work(()=>pick($("source-file").files[0]));
  $("resume-file").onchange=()=>work(()=>pick($("resume-file").files[0],true));
  $("source-group").onchange=()=>chooseGroup($("source-group").value);$("source-more").onclick=()=>{page++;selection();};$("source-prev").onclick=()=>{page=Math.max(0,page-1);selection();};
  function projectPageAt(n,restoreFocus=false){
    projectPage=n;projectList();
    // When the browsed project page changes, compact view must not show the
    // prior project's conversations under an unrelated group label.
    if(!wide.matches&&!projectNodes.has(activeGroup)){activeGroup="";page=0;collapsed=true;}
    selection();
    if(restoreFocus)(projectNodes.get(activeGroup)||projectNodes.get("")).button.focus({preventScroll:true});
  }
  $("project-prev").onclick=()=>projectPageAt(projectPage-1,true);
  $("project-next").onclick=()=>projectPageAt(projectPage+1,true);
  filterInput("project-query",()=>{if(selectionModel)projectPageAt(0);});
  wide.addEventListener("change",()=>{
    if(!selectionModel)return;
    if(!wide.matches&&!projectNodes.has(activeGroup)){
      $("project-query").value="";
      const i=selectionModel.summary().groups.findIndex(g=>g.id===activeGroup);
      projectPage=Math.max(0,Math.floor(i/ReaderCenterSelection.PAGE_SIZE));projectList();counts();
    }
    projectLayout();
  });
  $("selected-count").onclick=()=>{if(!selectionModel)return;selectedOnly=!selectedOnly;page=0;collapsed=false;$("source-group").disabled=selectedOnly;selection();};
  function cancelRefresh(){
    if(refreshing){
      sourceBlocked=true;
      $("refresh-status").textContent=L("刷新已取消，原目录及勾选保留；请重新核实来源后继续。","Refresh cancelled. Original directory and selections retained; verify source again before continuing.");
    }
    refreshing=false;$("refresh-source").disabled=false;
  }
  $("back-source").onclick=()=>{choosingSource=!choosingSource;sourceRun++;bindingRun++;cancelRefresh();updateWorkspace();if(choosingSource)$("web-source").focus();if(selectionModel)counts();};
  async function current(){
    await ReaderClient.trust;const d=(await storage.get("device")).device;
    if(d?.origin!==READER_ORIGIN)return null;return d;
  }
  function rememberedTargets(saved){
    const targets={...saved};
    if(source.kind!=="web")return targets;
    // Older web catalogues keyed some groups by a URL slug. Restore an explicit
    // choice (including Unclassified), but never choose between conflicting ones.
    const byId=new Map();
    for(const [key,target] of Object.entries(saved)){
      const id=key.startsWith("project:")&&ReaderRoutes.projectId(key.slice(8));
      if(!id)continue;
      const previous=byId.get(id),value=target||"";
      byId.set(id,previous!==undefined&&previous!==value?"unavailable":value);
    }
    for(const [id,target] of byId)targets["project:"+id]=target;
    return targets;
  }
  async function targets(lookup=false){
    const n=++targetRun,snapshot=source;bindingRun++;targetsReady=false;
    $("confirm-import").disabled=$("target-mode").disabled=$("target-mappings").inert=true;
    if($("bindings-status"))$("bindings-status").textContent="";
    const owner=await current();if(n!==targetRun||source!==snapshot)return;
    device=owner;updateWorkspace();
    $("pair-start").hidden=!!device;$("targets").hidden=!device;
    if(!device||!snapshot||snapshot.kind==="web"&&!snapshot.scope)return;
    const sourceScope=snapshot.scope,ownerScope=JSON.stringify([READER_ORIGIN,owner.id,owner.user,sourceScope]);
    if(mappingScope!==ownerScope){$("target-mappings").replaceChildren();projectDrafts.clear();sourceBindings.clear();}
    let caps,loaded,cached=false;
    try{
      caps=await (await ReaderClient.request(owner.id,"capabilities")).json();
      if(caps.protocol!==1||caps.import_profile!=="reader-chat-v1"||!caps.capture||!caps.resumable_capture)throw Error("upgrade-required");
      loaded=await (await ReaderClient.request(owner.id,"projects")).json();
    }catch(error){
      if(error.status===401){$("pair-start").hidden=false;$("targets").hidden=true;throw error;}
      if(error.status===403||!temporary(error))throw error;
      const cache=(await storage.get("importTargets")).importTargets;
      if(cache?.device!==owner.id||cache.user!==owner.user||cache.origin!==owner.origin)throw error;
      caps={cleared_source_rebind:cache.clearedSourceRebind===true};loaded=cache.projects;cached=true;
    }
    const {destination,batchMappings=[]}=await storage.get(["destination","batchMappings"]);
    const d=await current();if(n!==targetRun||source!==snapshot)return;
    if(d?.id!==owner.id||d.user!==owner.user)throw Error("owner-changed");
    projects=loaded.filter(p=>uuid(p.id)&&!p.default).map((p,i)=>{
      const name=ReaderRoutes.projectName(p.name,p.id);
      return {id:p.id,name,label:name||L(`名称未知的项目 ${i+1}`,`Unnamed project ${i+1}`)};
    });
    offlineTargets=cached;
    if(!cached)await navigator.locks.request("reader-device",async()=>{
      const live=await current();if(live?.id!==owner.id||live.user!==owner.user||live.origin!==owner.origin)throw Error("owner-changed");
      await storage.set({importTargets:{device:owner.id,user:owner.user,origin:owner.origin,clearedSourceRebind:caps.cleared_source_rebind===true,projects:projects.map(({id,name})=>({id,name}))}});
    });
    if(n!==targetRun||source!==snapshot)return;
    lookupCap=caps.source_lookup===true;bindingDetails=caps.cleared_source_rebind===true;webProject=caps.web_import_project===true;projectManagement=caps.project_management===true;
    const saved=batchMappings.find(m=>m.origin===READER_ORIGIN&&m.user===device.user&&m.source===source.scope);
    if(mappingScope!==ownerScope){
      mappings=saved?.targets?rememberedTargets(saved.targets):{};
      mappingScope=ownerScope;$("target-mode").value="groups";
      $("include-files").checked=destination?.device===device.id?!destination.textOnly:true;
    }
    if($("check-bindings")){$("check-bindings").hidden=!caps.source_lookup;$("check-bindings").disabled=false;
      $("check-bindings").textContent=L(`核对已选 ${chosen.size} 条的已有绑定`,`Check saved references for ${chosen.size} selected conversations`);}
    for(const [group,draft] of projectDrafts){
      if(!draft.result&&!draft.legacy)continue;
      const matches=projects.filter(p=>p.name===draft.name.trim()&&(!draft.result||p.id===draft.result));
      if(matches.length===1){mappings[group]=matches[0].id;projectDrafts.delete(group);}
      else if(draft.result)draft.note=L("项目已变更，请重新选择保存位置。","Project changed. Choose a destination again.");
    }
    targetsReady=true;$("target-mode").disabled=$("target-mappings").inert=false;
    renderTargets();
    // Choosing "Reader destination" is an explicit request to compare only the
    // selected references. Passive catalogue discovery still discloses none.
    if(lookup&&caps.source_lookup===true)await checkBindings();
    // Reattaching the exact source may continue a prior click, but merely
    // opening a legacy plan or a deliberately paused queue grants nothing.
    if(!authorizedQueue&&plan?.continueApproved&&!plan.userPaused&&ReaderBatch.owned(plan,owner,READER_ORIGIN)&&
      plan.source.kind===snapshot.kind&&plan.source.scope===snapshot.scope){
      authorizedQueue=plan.id;scheduleRecovery((await storage.get("jobs")).jobs||[]);
    }
  }
  function releaseProjectWindows(){
    for(const [group,draft] of projectDrafts){
      if(draft.busy||draft.legacy||draft.result)projectDrafts.set(group,{name:draft.name});
    }
  }
  async function confirmProject(group,draft){
    const owner=device,snapshot=source,scope=mappingScope,wanted=draft.name.trim();
    const live=()=>source===snapshot&&mappingScope===scope&&device?.id===owner.id&&device.user===owner.user&&projectDrafts.get(group)===draft;
    if(!targetsReady||!wanted||Array.from(wanted).length>120||draft.busy||!live())return;
    draft.busy=true;
    try{
      const now=await current();if(!live()||now?.id!==owner.id||now.user!==owner.user)return;
      const matches=projects.filter(p=>p.name===wanted);
      if(matches.length>1){draft.note=L("有多个同名项目，请从列表选择。","Several projects share that name. Choose from the list.");return;}
      const exact=matches[0];
      if(exact&&(!draft.result||draft.result===exact.id)){mappings[group]=exact.id;projectDrafts.delete(group);renderTargets(group);return;}
      renderTargets();
      if(projectManagement){
        const permissions=await (await ReaderClient.request(owner.id,"project-management")).json();
        if(!live())return;
        if(!permissions.allowed){draft.note=L("请先在「管理项目」中授权，再创建项目。","Authorize project management before creating a project.");return;}
        draft.requestId=draft.requestId||crypto.randomUUID();
        const created=await (await ReaderClient.request(owner.id,"project-management/projects",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({id:draft.requestId,name:wanted})})).json();
        if(!live()||!uuid(created.id))return;draft.result=created.id;
      }else if(webProject){
        const result=await ReaderClient.confirmProject(owner,wanted);
        if(!live()||!uuid(result))return;
        draft.result=result;
      }else if(!draft.legacy){
        await chrome.tabs.create({url:READER_ORIGIN+"/"});if(!live())return;
        draft.legacy=true;
        draft.note=L(`在 Reader 侧栏新建「${wanted}」，然后返回刷新项目。`,`Create “${wanted}” in the Reader sidebar, then return and refresh projects.`);
        return;
      }
      await targets();
    }catch{
      if(live())draft.note=L("尚未核实新项目。请刷新项目核对结果，或重新打开 Reader 确认。","Project not confirmed. Refresh projects to check the result, or reopen confirmation in Reader.");
    }finally{
      draft.busy=false;
      if(live())renderTargets(group,"button[type=submit]");
      else if(source===snapshot&&mappingScope===scope&&mappings[group]===draft.result)focusMapping(group);
    }
  }
  function focusMapping(group,selector="select"){
    const row=[...$("target-mappings").children].find(line=>line.dataset.group===group);
    row?.querySelector(selector)?.focus({preventScroll:true});
  }
  function renderTargets(focus,selector){
    mappingRevision++;
    const samples=new Map(),counts=new Map();
    for(const r of source.rows)if(chosen.has(r.id)&&!sourceBindings.get(r.id)){
      if(!samples.has(r.group))samples.set(r.group,r.title);
      counts.set(r.group,(counts.get(r.group)||0)+1);
    }
    const groups=$("target-mode").value==="one"&&samples.size?["*"]:[...samples.keys()];
    $("mapping-tools").hidden=managingProjects||samples.size<2;
    $("destination-summary").hidden=!samples.size;
    if(!samples.size)setDestinations(false);
    $("clear-map").hidden=!Object.keys(mappings).length;
    $("target-mappings").replaceChildren(...groups.map((g,i)=>{
      const name=g.startsWith("project:")?projectLabel(g):"";
      const value=Object.hasOwn(mappings,g)?mappings[g]||"":undefined;
      const count=g==="*"?[...counts.values()].reduce((n,v)=>n+v,0):counts.get(g);
      const draft=projectDrafts.get(g),line=ReaderProjectRow({id:"mapping-"+i,name,count,projects,value,draft,webCreate:webProject,inlineCreate:projectManagement,L,
        label:g==="*"?L("全部已选对话","All selected conversations"):groupName(g),
        sample:g.startsWith("project:")&&!name?ReaderRoutes.projectName(samples.get(g),g.slice(8)):"",
        selectValue:next=>{if(!targetsReady||!line.isConnected||next==="unset"||next==="unavailable")return;projectDrafts.delete(g);mappings[g]=next;renderTargets(g);},
        edit:()=>{if(!targetsReady||!line.isConnected)return;projectDrafts.set(g,{name:g.startsWith("project:")?projectLabel(g):""});renderTargets(g,"input");},
        cancel:()=>{projectDrafts.delete(g);renderTargets(g);},
        submit:()=>confirmProject(g,draft)});
      line.dataset.group=g;line.sourceSample=ReaderRoutes.projectName(samples.get(g),g.slice(8));return line;
    }));
    confirmCopy();if(focus)focusMapping(focus,selector);
  }
  function destinationReady(row){const key=$("target-mode").value==="one"?"*":row.group;
    return !!sourceBindings.get(row.id)||(!projectDrafts.has(key)&&Object.hasOwn(mappings,key)&&(!mappings[key]||projects.some(p=>p.id===mappings[key])));}
  function confirmCopy(){
    const rows=source.rows.filter(r=>chosen.has(r.id)&&!submitted.has(r.id)), n=rows.filter(destinationReady).length;
    const unchecked=lookupCap&&rows.some(r=>!sourceBindings.has(r.id));
    $("confirm-import").disabled=!canTarget()||!targetsReady||!(n||unchecked);
    $("confirm-import").textContent=offlineTargets&&n?L(`加入队列（${n} 条）`,`Queue ${n}`):n&&rows.filter(destinationReady).every(r=>sourceBindings.get(r.id))?L(`更新 ${n} 条`,`Update ${n} conversations`):n?L(`导入 ${n} 条`,`Import ${n}`):unchecked?L("核对已有对话","Check existing conversations"):L("导入","Import");
    $("confirm-summary").textContent="";
    const missing=rows.filter(r=>!destinationReady(r)).length;
    $("destination-summary").textContent=missing?L(`保存位置 · ${missing} 条待选择`,`Destinations · ${missing} to choose`):L("保存位置","Destinations");
    $("destination-settings").dataset.unresolved=missing?"true":"";
    $("append-policy").hidden=true;$("check-bindings").hidden=true;
  }
  async function checkBindings(forClick=false){
    if($("check-bindings").disabled||!targetsReady)return;
    const snapshot=source,owner=await current(),ids=source.rows.filter(r=>chosen.has(r.id)&&!submitted.has(r.id)&&(forClick===true&&bindingDetails||!sourceBindings.has(r.id))).map(r=>r.id),n=++bindingRun;
    if(!owner||owner.id!==device?.id||owner.user!==device.user)throw Error("owner-changed");
    $("check-bindings").disabled=true;let found=0,read=0;
    const valid=async()=>{
      const now=await current();
      if(n!==bindingRun||source!==snapshot)throw new DOMException("Cancelled","AbortError");
      if(now?.id!==owner.id||now?.user!==owner.user)throw Error("owner-changed");
    };
    try{
      for(const id of ids){sourceBindings.delete(id);bindingProofs.delete(id);}
      renderTargets();
      for(const id of ids){
        await valid();
        let r;
        try{r=await (await ReaderClient.request(owner.id,"sources/status",{method:"POST",headers:{"Content-Type":"application/json"},
          body:JSON.stringify({source_id:id,...(forClick===true&&bindingDetails?{binding_details:true}:{})})})).json();}
        catch(e){if(forClick===true&&bindingDetails&&temporary(e)){await valid();continue;}throw e;}
        await valid();
        if(!r||!Object.hasOwn(r,"conversation_id")||r.conversation_id!==null&&!uuid(r.conversation_id))throw Error("operation-unconfirmed");
        if(forClick===true&&bindingDetails&&r.conversation_id===null&&[r.rebind,r.cleared_generation].every(v=>typeof v==="string"&&/^[a-f0-9]{64}$/.test(v)))
          bindingProofs.set(id,{rebind:r.rebind,generation:r.cleared_generation});
        sourceBindings.set(id,r.conversation_id);found+=uuid(r.conversation_id)?1:0;read++;
        confirmCopy();
        $("bindings-status").textContent=L(`已核对 ${read}/${ids.length} 条；${found} 条找到绑定。绑定不代表内容一致。`,
          `Checked ${read}/${ids.length}; ${found} saved references. A reference does not prove identical content.`);

      }
      await valid();renderTargets();for(const li of $("source-rows").children){const meta=li.querySelector(".meta");if(meta&&sourceBindings.get(li.dataset.id)&&!meta.querySelector(".bound-badge"))meta.append(el("span",L(" · 增量更新"," · Update existing"),"bound-badge"));}
    }finally{if(n===bindingRun)$("check-bindings").disabled=false;}
  }
  $("check-bindings").onclick=()=>work(checkBindings);
  function setDestinations(open,focus=false){
    if(!open&&managingProjects)closeProjectManager();
    $("destination-options").hidden=!open;
    $("destination-summary").setAttribute("aria-expanded",String(open));
    if(focus)(open?$("target-mappings").querySelector("select"):$("destination-summary"))?.focus({preventScroll:true});
  }
  $("destination-summary").onclick=()=>setDestinations($("destination-options").hidden,true);
  $("destination-close").onclick=()=>setDestinations(false,true);
  document.addEventListener("pointerdown",e=>{if(!$("destination-options").hidden&&!$("destination-settings").contains(e.target))setDestinations(false);});
  document.addEventListener("keydown",e=>{if(e.key!=="Escape"||$("destination-options").hidden||document.querySelector("dialog[open]"))return;
    e.preventDefault();e.stopImmediatePropagation();if(managingProjects){closeProjectManager();$("new-project").focus();}else setDestinations(false,true);},true);
  addEventListener("reader-surface-state",e=>{if(e.detail?.active!==false)return;
    setDestinations(false);
    for(const d of document.querySelectorAll("dialog[open]"))d.close();
  });
  $("target-mode").onchange=()=>{releaseProjectWindows();renderTargets();};$("reload-projects").onclick=()=>work(()=>targets(true));
  const manager=ReaderProjectManager({root:$("project-manager"),L,current,onReconnect:()=>work(()=>pairing("reconnect")),
    onChange:(items,owner)=>{
      if(device?.id!==owner.id||device.user!==owner.user)return;
      projects=items.filter(p=>uuid(p.id)&&!p.default).map((p,i)=>({id:p.id,name:ReaderRoutes.projectName(p.name,p.id),label:ReaderRoutes.projectName(p.name,p.id)||L(`名称未知的项目 ${i+1}`,`Unnamed project ${i+1}`)}));
      if(selectionModel&&source){renderTargets();$("mapping-tools").hidden=true;}
    }});
  function closeProjectManager(){
    managingProjects=false;manager.close();$("project-manager").hidden=true;$("mapping-body").hidden=false;$("target-tools").hidden=false;$("project-manager-back").hidden=true;
    text("destination-title","保存位置","Save to");if(targetsReady&&source&&chosen.size)renderTargets();
  }
  $("project-manager-back").onclick=()=>{closeProjectManager();$("new-project").focus({preventScroll:true});};
  $("new-project").onclick=()=>work(async()=>{
    if(!device)return;
    if(!projectManagement){$("bindings-status").textContent=L("请先更新 Reader，才能在插件内管理项目。","Update Reader to manage projects inside the extension.");return;}
    managingProjects=true;$("mapping-body").hidden=true;$("target-tools").hidden=true;$("mapping-tools").hidden=true;$("project-manager").hidden=false;$("project-manager-back").hidden=false;
    text("destination-title","管理项目","Manage projects");$("project-manager-back").focus();await manager.open(device);
  });
  async function pairing(action){
    const p=await ReaderClient.pair(action);$("pair-info").hidden=!p||!!p.connected;$("pair-start").hidden=!!p;
    $("short-code").textContent=p?.code||"";
    if(p?.connected){clearInterval(pairTimer);await targets();}else if(p&&(action==="start"||action==="reconnect"||action==="status")){
      clearInterval(pairTimer);pairTimer=setInterval(()=>work(()=>pairing("poll")),5100);
    }else if(!p)clearInterval(pairTimer);
  }
  $("pair-start").onclick=()=>work(()=>pairing(device?"reconnect":"start"));$("pair-cancel").onclick=()=>work(()=>pairing("cancel"));
  $("clear-map").onclick=()=>work(async()=>{const owner=device,scope=source?.scope;if(!owner||!scope)return;
    await navigator.locks.request("reader-device",async()=>{const live=await current();if(live?.id!==owner.id||live.user!==owner.user)throw Error("owner-changed");
      const {batchMappings=[]}=await storage.get("batchMappings");await storage.set({batchMappings:batchMappings.filter(m=>!(m.user===owner.user&&m.origin===READER_ORIGIN&&m.source===scope))});});
    if(device?.id===owner.id&&source?.scope===scope){mappings={};projectDrafts.clear();submitted.clear();renderTargets();}});
  async function savePlan(patch,id=plan?.id){
    return navigator.locks.request("reader-batch-plan",async()=>{
      const {snapshot,current}=await storedPlan(id),next={...current,...patch};await storage.set(ReaderBatch.patchPlan(snapshot,next));
      if(plan?.id===id)plan=next;return next;
    });
  }
  async function changeItems(change){
    await navigator.locks.request("reader-batch-plan",async()=>{
      const {snapshot,current}=await storedPlan();
      plan={...current,items:change(current.items,snapshot.jobs||[])};
      await storage.set(ReaderBatch.patchPlan(snapshot,plan));
    });
  }
  async function claimItem(key,id){
    return navigator.locks.request("reader-batch-plan",async()=>{
      const {snapshot,current:plan}=await storedPlan(id);
      const item=plan.items.find(i=>i.key===key);
      if(!ReaderBatch.executable(item))return null;
      const j=(snapshot.jobs||[]).find(j=>j.key===key);
      if(!j||!j.iid&&!j.packageReady&&!j.active&&!ReaderProgress.scheduledCheck(j)&&!["cancelled","review","result-unavailable"].includes(j.phase)){
        const sourceKey=await ReaderProgress.sourceKey(item.id);
        return navigator.locks.request("reader-start:"+sourceKey,async()=>{
          const list=(await storage.get("jobs")).jobs||[];
          if(list.some(other=>other.key!==item.key&&other.device===plan.device&&other.sourceKey===sourceKey&&other.mode!=="append"&&ReaderProgress.holdsSource(other))){
            await writeJob(plan,item,{phase:"source-busy",active:false});return null;
          }
          await writeJob(plan,item,{phase:"source-starting",active:false,sourceKey});return item;
        });
      }
      return item;
    });
  }
  async function storedPlan(id=plan?.id){
    const snapshot=await storage.get(["device","batchPlan","batchBacklog","jobs"]),current=ReaderBatch.plans(snapshot).find(p=>p.id===id);
    if(!ReaderBatch.owned(current,snapshot.device,READER_ORIGIN))throw Error("owner-changed");
    return {snapshot,current};
  }
  function observeTasks(keys){return chrome.runtime.sendMessage({kind:"observe-tasks",origin:READER_ORIGIN,...(keys?{keys}:{})}).catch(()=>{});}
  async function writeJob(plan,item,patch){
    await navigator.locks.request("reader-jobs",async()=>{
      const {device:d,jobs=[]}=await storage.get(["device","jobs"]);if(!ReaderBatch.owned(plan,d,READER_ORIGIN))throw Error("owner-changed");
      const j=jobs.find(j=>j.key===item.key);patch={...patch,changedAt:ReaderProgress.stateTime(j,patch)};if(j)Object.assign(j,patch);
      else jobs.push({key:item.key,device:plan.device,local:true,batch:plan.id,title:item.title,mode:"save",...(item.approval?{approval:item.approval}:{}),...patch});
      await storage.set({jobs});
    });
  }
  async function command(key,op="check",extra={},actor=plan){
    const wake=await chrome.runtime.sendMessage({kind:"wake",origin:READER_ORIGIN});if(!wake?.ok)throw Error("background-unavailable");
    const r=await chrome.runtime.sendMessage({kind:"panel-host",origin:actor.origin,device:actor.device,op,key,...extra});
    if(!r?.ok)throw Error(Object.hasOwn(errors,r?.error)?r.error:"operation-unconfirmed");
  }
  async function replaceFailed(item,plan,source){
    if(!source||source.scope!==plan.source.scope||source.kind!==plan.source.kind)return null;
    await command(item.key,"observe",{},plan);
    const caps=await (await ReaderClient.request(plan.device,"capabilities")).json();
    if(caps.source_lookup!==true)return null;
    const binding=await (await ReaderClient.request(plan.device,"sources/status",ReaderClient.json("POST",{source_id:item.id}))).json();
    if(!binding||!Object.hasOwn(binding,"conversation_id")||binding.conversation_id!==item.existing)return null;
    if(item.project&&!(await (await ReaderClient.request(plan.device,"projects")).json()).some(p=>p.id===item.project&&!p.default))return null;
    return navigator.locks.request("reader-batch-plan",()=>navigator.locks.request("reader-jobs",async()=>{
      const {snapshot,current}=await storedPlan(plan.id),old=current.items.find(i=>i.key===item.key);
      const parent=snapshot.jobs.find(j=>j.key===item.key&&j.device===current.device);
      if(!ReaderBatch.executable(old)||!ReaderProgress.canRecapture(parent)||parent.intent.scope!==current.source.scope||
        parent.intent.user!==current.user||parent.intent.project!==old.project||parent.intent.existing!==old.existing||parent.intent.textOnly===current.attachments)return null;
      const fresh={...old,key:crypto.randomUUID(),replacementOf:old.key};
      const sourceKey=await ReaderProgress.sourceKey(old.id);
      if(snapshot.jobs.some(j=>j.key!==old.key&&j.sourceKey===sourceKey&&j.device===current.device&&j.mode!=="append"&&ReaderProgress.holdsSource(j)))return null;
      parent.replacedBy=fresh.key;parent.recaptureUsed=true;
      snapshot.jobs.push({key:fresh.key,mode:"save",device:current.device,batch:current.id,sourceKey,title:old.title,local:true,
        phase:"source-starting",active:false,startedAt:Date.now(),replacementOf:old.key,sourceRef:old.id,intent:parent.intent});
      plan={...current,items:current.items.map(i=>i.key===old.key?fresh:i)};
      await storage.set({...ReaderBatch.patchPlan(snapshot,plan),jobs:snapshot.jobs});return fresh;
    }));
  }
  $("confirm-import").onclick=()=>work(async()=>{
    if(submitting||$("confirm-import").disabled||!canTarget())return;
    submitting=true;$("confirm-import").setAttribute("aria-busy","true");updateWorkspace();
    try{
    const initial=source,selected=new Set(chosen);$("selection-step").inert=true;$("target-mappings").inert=true;
    if(lookupCap){if($("check-bindings").disabled)throw Error("review-changed");await checkBindings(true);}
    if(source!==initial||selected.size!==chosen.size||[...selected].some(id=>!chosen.has(id)))return;
    if(!source.rows.some(r=>chosen.has(r.id)&&!submitted.has(r.id)&&destinationReady(r))){confirmCopy();return;}
    const snapshot=source,epoch=targetRun,revision=mappingRevision,scope=mappingScope,d=await current();
    const stillConfirmed=()=>!sourceBlocked&&source===snapshot&&epoch===targetRun&&revision===mappingRevision&&scope===mappingScope&&!$("confirm-import").disabled;
    if(!stillConfirmed())return;
    if(!d||d.id!==device?.id||d.user!==device.user)throw Error("owner-changed");
    const rows=source.rows.filter(r=>chosen.has(r.id)&&!submitted.has(r.id)&&destinationReady(r)),fixed={};
    const needsDestination=new Set(rows.filter(r=>!sourceBindings.get(r.id)).map(r=>r.group));
    for(const row of rows)fixed[row.group]=needsDestination.has(row.group)?mappings[$("target-mode").value==="one"?"*":row.group]||null:null;
    const next=ReaderBatch.create({device:d,origin:READER_ORIGIN,source:{kind:source.kind,scope:source.scope,...(source.kind==="web"?{catalog:source.catalog,tab:source.tab}: {})},rows,targets:fixed,attachments:$("include-files").checked});
    if(bindingDetails)next.continueApproved=true;
    next.projectLabels=Object.fromEntries([...new Set(rows.map(r=>r.group))].filter(ReaderRoutes.groupKey).map(g=>[g,groupName(g)]));
    for(const item of next.items){
      if(sourceBindings.has(item.id))item.existing=sourceBindings.get(item.id);
      if(uuid(item.existing))item.project=null;
      if(bindingDetails)item.approval={version:1,device:d.id,user:d.user,scope:next.source.scope,key:item.key,
        sourceKey:await ReaderProgress.sourceKey(item.id),project:item.project,existing:item.existing??null,textOnly:!next.attachments,rebind:null,
        ...(sourceBindings.has(item.id)?bindingProofs.get(item.id):{lookupPending:true,sourceRef:item.id})};
    }
    const previousPlans=ReaderBatch.plans(await storage.get(["batchPlan","batchBacklog"]));
    const overlap=previousPlans.filter(p=>ReaderBatch.owned(p,d,READER_ORIGIN)&&p.source.scope===next.source.scope)
      .flatMap(p=>p.items.filter(i=>chosen.has(i.id)).map(i=>i.key));
    if(overlap.length)await observeTasks(overlap);
    await navigator.locks.request("reader-batch-plan",()=>navigator.locks.request("reader-jobs",async()=>{
      const snapshot=await storage.get(["device","batchPlan","batchBacklog","jobs"]),{device:now,jobs=[]}=snapshot;
      if(now?.id!==d.id||now.user!==d.user||now.origin!==READER_ORIGIN)throw Error("owner-changed");
      if(!stillConfirmed())throw Error("source-changed");
      const retained=ReaderBatch.plans(snapshot).filter(p=>ReaderBatch.owned(p,now,READER_ORIGIN)&&p.items.some(i=>ReaderBatch.needsPlan(i,jobs)));
      ReaderBatch.reconcile(next,retained,jobs);
      let updated=false;
      for(const item of next.items){
        if(!item.approval||item.conflictKey)continue;
        item.approval.key=ReaderBatch.jobKey(item);
        if(!item.keptKey){
          const waiting=jobs.find(j=>j.key===item.key&&j.device===d.id&&ReaderBatch.unsentWait(j)&&j.sourceKey===item.approval.sourceKey);
          if(waiting){Object.assign(waiting,{batch:next.id,approval:item.approval});updated=true;}
          continue;
        }
        const j=jobs.find(j=>j.device===d.id&&j.key===item.keptKey&&j.batch===item.keptInPlan&&j.sourceKey===item.approval.sourceKey);
        if(!j||!uuid(j.iid)||j.mode!=="save"||j.replacementOf||j.replacedBy||!["review","check","received","processing","resource-wait"].includes(j.phase))continue;
        // The original row proves how this source was captured. A new click
        // may continue that same upload, never repurpose or rebuild its bytes.
        Object.assign(j,{approval:item.approval,skipApproval:false,blockedReceipt:null});
        if(!j.active&&(!j.review||ReaderProgress.reviewPolicy(j,j.review).clean||!j.review.source_key)){
          Object.assign(j,{phase:"received",active:true,review:null});
        }
        updated=true;
      }
      await storage.set({batchPlan:next,batchBacklog:retained,...(updated?{jobs}:{})});
    }));clearRecovery();recoveryDelay=5000;plan=next;for(const r of rows)submitted.set(r.id,next.id);confirmCopy();returnToSelection();
    // Remember only at the explicit commit boundary, never while viewing or
    // changing a mapping. A queued import retains its fixed destination.
    await navigator.locks.request("reader-device",async()=>{
      const now=await current();if(now?.id!==d.id||now.user!==d.user)throw Error("owner-changed");
      const {batchMappings=[]}=await storage.get("batchMappings");
      const old=batchMappings.find(m=>m.origin===READER_ORIGIN&&m.user===d.user&&m.source===snapshot.scope);
      const remembered={...old?.targets};
      // An update did not choose a new project: do not overwrite a remembered
      // new-import destination with null just because all selected rows exist.
      for(const group of needsDestination)if(next.items.some(i=>ReaderBatch.executable(i)&&i.group===group&&!uuid(i.existing)))remembered[group]=fixed[group];
      await storage.set({batchMappings:[...batchMappings.filter(m=>m!==old),
        {origin:READER_ORIGIN,user:d.user,source:snapshot.scope,targets:remembered,labels:{...old?.labels,...next.projectLabels}}]});
    });
    await ReaderClient.rememberSources(d,next.items.filter(i=>!i.conflictKey).map(i=>i.id));
    submitting=false;$("selection-step").inert=false;$("target-mappings").inert=!targetsReady;updateWorkspace();return runQueue(false,true,false,next);
    }finally{submitting=false;$("selection-step").inert=false;$("target-mappings").inert=!targetsReady;$("confirm-import").removeAttribute("aria-busy");updateWorkspace();}
  });
  const isolatedSourceFailure=d=>d?.category==="source"&&["SOURCE_FORMAT_INVALID","SOURCE_PAGE_INVALID","SOURCE_PAGE_CHANGED","SOURCE_BRANCH_UNVERIFIED","SOURCE_ATTACHMENT_FAILED"].includes(d.code);
  async function requestReceipt(plan,item){
    const receipt=await (await ReaderClient.request(plan.device,"requests/"+item.key)).json();
    if(!receipt||!Object.hasOwn(receipt,"id")||receipt.id!==null&&!uuid(receipt.id))
      throw Object.assign(Error("Receipt unconfirmed"),{code:"UPLOAD_RECEIPT_INVALID"});
    return receipt;
  }
  async function stage(item,plan,source){
    const journal=(i,patch)=>writeJob(plan,i,patch);
    if(!source||source.scope!==plan.source.scope)throw Error("source-needed");
    if(source.kind==="web"){
      const r=await chrome.runtime.sendMessage({kind:"batch-capture",plan:plan.id,key:item.key});
      if(r?.error==="receipt-invalid")throw Object.assign(Error("Receipt unconfirmed"),{code:"UPLOAD_RECEIPT_INVALID"});
      if(!r?.ok)throw Error(r?.error||"source-changed");
      if(uuid(r.received)){await journal(item,{iid:r.received,phase:"received",active:true});return;}
      const until=Date.now()+35000;
      for(;;){
        const j=((await storage.get("jobs")).jobs||[]).find(j=>j.key===item.key);
        if(j?.active||j?.iid||j?.packageReady)return;
        if(j?.phase==="capture-interrupted"&&isolatedSourceFailure(j.diagnostic))return false;
        if(j?.phase!=="source-starting"||Date.now()>until)throw Error("source-unavailable");
        await new Promise(r=>setTimeout(r,300));
      }
    }
    return navigator.locks.request("reader-local-"+item.key,async()=>{
      const d=await current();if(!ReaderBatch.owned(plan,d,READER_ORIGIN))throw Error("owner-changed");
      const receipt=await requestReceipt(plan,item);
      if(uuid(receipt.id)){await journal(item,{iid:receipt.id,phase:"received",active:true});return;}
      const latest=((await storage.get("jobs")).jobs||[]).find(j=>j.key===item.key);
      if(!latest||latest.device!==d.id)throw Error("owner-changed");
      if(latest.iid||latest.packageReady||latest.active||latest.phase==="cancelled")return;
      let dir,sealed=false,lastStep={stage:"index",done:0};
      const report=ReaderProgress.throttle(p=>{lastStep=p;if(tasksOpen)display.update(p);void journal(item,{step:p}).catch(()=>{});},600);
      const check=()=>{if(ownerChanged)throw Error("owner-changed");if(stop)throw new DOMException("Paused","AbortError");};
      try{
        await journal(item,{phase:"reading",active:true,step:lastStep,diagnostic:null});
        dir=await (await root).getDirectoryHandle(item.key,{create:true,device:d.id,fresh:true});
        const built=await source.build(item.id,dir,{attachments:plan.attachments,check,report:report.update});check();
        if(!ReaderBatch.owned(plan,await current(),READER_ORIGIN))throw Error("owner-changed");
        for await(const [name] of dir)if(name!=="import.zip")await dir.removeEntry(name);
        report.flush();
        await journal(item,{phase:"upload-paused",active:false,packageReady:true,partial:built.partial,losses:built.losses,coverage:built.coverage||null,
          ...(Object.hasOwn(item,"existing")?{intent:{version:1,user:plan.user,scope:plan.source.scope,branch:plan.source.scope,textOnly:!plan.attachments,
            project:item.project,existing:item.existing}}:{}),
          binding:{size:built.file.size,sha256:built.sha256,project:item.project,excerpt:false},step:null});sealed=true;
      }catch(e){
        report.flush();
        // A source picker can also raise NotAllowedError. Attribute it to
        // staging only if the selected output folder really lost access.
        if(e.name==="NotAllowedError"&&dir?.checkAccess){
          try{await dir.checkAccess();}catch(denied){e=denied;}
        }
        const full=e.name==="QuotaExceededError"||e.message==="storage-full";
        const diagnostic=full?{category:"local-storage",code:"LOCAL_STORAGE_FULL",stage:lastStep.stage,recovery:"free_storage"}:ReaderProgress.sourceDiagnostic(e,lastStep.stage);
        await journal(item,{phase:full?"storage-full":"capture-interrupted",active:false,step:lastStep,diagnostic});
        // Only a definitively invalid individual record can release the queue.
        // Storage, owner, file access and pause failures still affect the batch.
        if(isolatedSourceFailure(diagnostic))return false;
        throw e;
      }
      finally{report.close();if(dir&&!sealed)await (await root).removeEntry(item.key,{recursive:true}).catch(()=>{});}
    });
  }
  function pendingRead(item,actor,jobs){
    const j=jobs.find(j=>j.key===item.key);
    return ReaderBatch.executable(item)&&item.approval?.key===item.key&&(ReaderBatch.unsentWait(j)||!j&&actor.continueApproved);
  }
  function scheduleRecovery(jobs){
    if(closed||running||submitting||!plan||plan.userPaused||authorizedQueue!==plan.id||!source||source.scope!==plan.source.scope||stop)return;
    const pending=plan.items.some(i=>pendingRead(i,plan,jobs));
    if(!pending&&!plan.items.some(i=>!attemptedHere.has(i.key)&&ReaderProgress.canRecapture(jobs.find(j=>j.key===i.key))))return;
    if(recoveryTimer)return;
    const id=plan.id;
    recoveryTimer=setTimeout(()=>{recoveryTimer=null;if(!running&&!closed&&plan?.id===id&&authorizedQueue===id&&!stop)void work(()=>runQueue(false,false,true));},pending?recoveryDelay:300);
    recoveryDelay=pending?Math.min(60000,recoveryDelay*2):5000;
  }
  async function runQueue(retry=false,enqueue=false,recoverOnly=false,requestedPlan=plan,onlyKey=null){
    if((running&&!enqueue)||!requestedPlan)return;
    const requested=requestedPlan.id,input=source,dir=sourceDirName,offline=offlineTargets;
    if(dir)heldDirs.set(dir,1+(heldDirs.get(dir)||0));try{
    await navigator.locks.request("reader-batch-run",{ifAvailable:!enqueue},async lock=>{
      if(!lock){if(recoverOnly)return;throw Error("queue-open");}if(closed||recoverOnly&&authorizedQueue!==requested)return;
      let {current:plan}=await storedPlan(requested);if(recoverOnly&&plan.userPaused)return;
      const journal=(i,patch)=>writeJob(plan,i,patch);activeRun=requested;
      running=true;stop=false;ownerChanged=false;
      let claimed;
      try{
        plan=await savePlan({paused:false,...(!recoverOnly&&plan.userPaused?{userPaused:false}:{})},requested);authorizedQueue=plan.id;
        const wake=await chrome.runtime.sendMessage({kind:"wake",origin:READER_ORIGIN});
        if(!wake?.ok)throw Error("background-unavailable");
        if(offline){
          const cap=await (await ReaderClient.request(plan.device,"capabilities")).json();
          if(cap.protocol!==1||cap.import_profile!=="reader-chat-v1"||!cap.capture||!cap.resumable_capture)throw Error("upgrade-required");
          offlineTargets=false;
        }
        const jobs=(await storage.get("jobs")).jobs||[],items=ReaderBatch.candidates(plan,jobs,retry)
          .filter(i=>!onlyKey||i.key===onlyKey)
          .filter(i=>!recoverOnly||pendingRead(i,plan,jobs)||
            !attemptedHere.has(i.key)&&ReaderProgress.canRecapture(jobs.find(j=>j.key===i.key)));
        for(let pos=0;pos<items.length;pos++){
          const candidate=items[pos];
          if(stop)break;if(!ReaderBatch.owned(plan,await current(),READER_ORIGIN))throw Error("owner-changed");
          let item=await claimItem(candidate.key,requested);if(!item)continue;claimed=item;
          let j=((await storage.get("jobs")).jobs||[]).find(j=>j.key===item.key);
          // A source capture or accepted server job can outlive this view.
          // Let its host reconcile the existing operation, never start a second one.
          while(j?.active&&!j.iid&&!stop){
            await renderTasks();await new Promise(r=>setTimeout(r,700));
            if(!ReaderBatch.owned(plan,await current(),READER_ORIGIN))throw Error("owner-changed");
            j=((await storage.get("jobs")).jobs||[]).find(j=>j.key===item.key);
          }
          if(stop)break;
          if(ReaderBatch.success(j)||j?.active||["review","cancelled","result-unavailable","other-transfer"].includes(j?.phase))continue;
          if(j?.phase==="attention"){
            if(ReaderProgress.canRecapture(j)){
              attemptedHere.add(item.key);
              item=await replaceFailed(item,plan,input);if(!item)continue;claimed=item;j=null;
            }else if(!retry||j.recoveryAction!=="retry")continue;
          }
          if(!j?.iid&&!j?.packageReady){
            // Even an interrupted or unknown result must query its original receipt first.
            let receipt;
            try{receipt=await requestReceipt(plan,item);}catch(error){
              if(item.approval&&temporary(error)){await journal(item,{phase:"waiting-reader",active:false});continue;}
              if(error.code!=="UPLOAD_RECEIPT_INVALID")throw error;
              await journal(item,{phase:"upload-unknown",active:false,diagnostic:{category:"protocol",stage:"upload",code:error.code}});continue;
            }
            if(uuid(receipt.id)){await journal(item,{iid:receipt.id,phase:"received",active:true});}
            else try{if(await stage(item,plan,input)===false)continue;}catch(e){
              if(item.approval&&temporary(e)){await journal(item,{phase:"waiting-reader",active:false});continue;}
              if(e.code==="UPLOAD_RECEIPT_INVALID"){await journal(item,{phase:"upload-unknown",active:false,diagnostic:{category:"protocol",stage:"upload",code:e.code}});continue;}
              if(e.message!=="source-busy")throw e;
              await journal(item,{phase:"source-busy",active:false});continue;
            }
          }
          if(stop)break;
          j=((await storage.get("jobs")).jobs||[]).find(j=>j.key===item.key);
          if(!j?.active&&!ReaderProgress.scheduledCheck(j))await command(item.key,j?.iid?(retry&&j.recoveryAction==="retry"?"retry":"observe"):"check",{},plan);
          for(;;){
            await renderTasks();j=((await storage.get("jobs")).jobs||[]).find(j=>j.key===item.key);
            if(!j?.active||j.iid)break;
            if(stop)break;await new Promise(r=>setTimeout(r,700));
            if(!ReaderBatch.owned(plan,await current(),READER_ORIGIN))throw Error("owner-changed");
          }
          if(ReaderProgress.canRecapture(j)&&!items.slice(pos+1).some(i=>i.key===item.key))items.push(item);
        }
      }catch(e){
        const j=((await storage.get("jobs")).jobs||[]).find(j=>j.key===claimed?.key);
        if(j?.phase==="source-starting"&&!j.active&&!j.iid&&!j.packageReady)
          await journal(claimed,{phase:temporary(e)?"waiting-reader":e.code==="UPLOAD_RECEIPT_INVALID"?"upload-unknown":"capture-interrupted",active:false,
            diagnostic:e.code==="UPLOAD_RECEIPT_INVALID"?{category:"protocol",stage:"upload",code:e.code}:ReaderProgress.sourceDiagnostic(e)}).catch(()=>{});
        if(temporary(e)){offlineTargets=true;throw Error("reader-offline");}
        throw e;
      }finally{running=false;activeRun=null;await savePlan({paused:true},requested).catch(()=>{});await renderTasks();scheduleRecovery((await storage.get("jobs")).jobs||[]);}
    });
    }finally{if(dir){const count=heldDirs.get(dir)-1;if(count)heldDirs.set(dir,count);else heldDirs.delete(dir);await releaseDir(dir);}}
  }
  function stateCopy(j,item){
    if(item.conflictKey)return L("导入设置不同，需选择","Different import settings; choose which to use");
    if(item.keptInPlan&&!j)return L("保留在原任务，本次不重复发送","Kept in the original task; not submitted again");
    if(item.skipped)return L("本次已跳过，原件未改；待核对资料保留在 Reader","Skipped in this plan; original unchanged. Review remains available in Reader.");
    if(item.cancelled&&!j?.iid)return L("未发送，已取消","Cancelled before submission");
    if(!j)return L("等待读取","Waiting to read");
    if(ReaderProgress.scheduledCheck(j))return L("等待自动核对收据","Receipt check scheduled");
    if(j.recoveryAction==="manual-resume")return L("Reader 已暂停，原文件已保留","Paused in Reader; the original file is retained");
    const reason=ReaderProgress.failureLabel(j,zh);
    if(reason)return reason;
    if(j.diagnostic?.code==="STAGING_FOLDER_UNAVAILABLE")return j.packageReady?
      L("上传包仍在原文件夹。请在「暂存位置」重新授权原文件夹后续传。","The upload is in the original folder. Restore its access under Staging location to resume."):errors["staging-folder"];
  if(j.receiptIssue?.category==="permission"||j.phase==="access-denied")return L("Reader 未允许此操作，请核对账户权限","Reader has not allowed this action. Check account permissions.");
  if(j.receiptIssue)return j.receiptIssue.category==="auth"?L("连接 Reader 后可继续","Reconnect to Reader to continue"):L("等待 Reader 确认结果","Waiting for Reader to confirm");
    if(j.active){const measured=ReaderProgress.batchText(j,zh);if(measured)return measured;}
    if(j.review&&!j.active)return ReaderProgress.reviewReasons(j,zh).join(" · ")||L("选择本次如何保存","Choose how to save this item");
    if(j.phase==="done"){
      if(j.result?.completeness==="partial"||j.partial)return L("已保存可用内容","Available content saved");
      if(j.result?.completeness!=="complete")return L("已保存，未提供完整性明细","Saved; no completeness details");
      return {created:L("已保存","Saved"),unchanged:L("无变化","Already saved; unchanged"),
        appended:L(`已在末尾追加 ${j.result.added_messages} 条消息`,`${j.result.added_messages} messages appended`),
        separate_copy:L("已另存，原件未改","Saved separately; original unchanged")}[j.result.action]||L("已处理","Processed");
    }
    return {"source-starting":L("准备读取","Preparing to read"),received:L("Reader 已接收","Received by Reader"),queued:L("等待写入","Queued"),reading:L("正在读取","Reading"),"capture-interrupted":ReaderProgress.sourceReason(j.diagnostic?.code,zh)||L("读取已暂停，未发送","Reading paused; not sent"),
      "storage-full":errors["storage-full"],review:L("需要核对，尚未保存","Needs review; not saved"),
      "upload-paused":L("上传暂停，原包保留","Upload paused; original package retained"),reconnect:L("需重新授权","Reconnect required"),
      "upload-unknown":L("等待 Reader 确认","Waiting for Reader to confirm"),check:L("状态待核对","Status unconfirmed"),attention:L("上次未能导入","Last import did not finish"),
      "waiting-reader":L("已排队，连接 Reader 后继续","Queued until Reader is available"),
      "source-busy":L("此对话已有任务","This conversation has an existing task"),"other-transfer":L("已排队，等待上传","Queued for upload"),
      "instance-limit":L("Reader 导入配额不足","Reader import allowance exceeded"),"server-storage":L("Reader 空间不足","Reader storage is full"),
      "upload-rejected":L("上传被拒绝，未保存","Upload rejected; not saved"),"resource-wait":L("等待 Reader 可用内存","Waiting for Reader memory"),
      cancelled:L("已取消","Cancelled"),"result-unavailable":L("原记录不可用","Saved record unavailable")}[j.phase]||(j.active?L("Reader 正在处理","Reader is processing"):L("需检查收据","Check receipt"));
  }
  function rowDecisions(actions,item,j,actor){
    if(item.skipped||item.cancelled)return;
    const id=actor.id,key=ReaderBatch.jobKey(item);
    const button=(action,label,fn)=>{const b=btn(label,fn);b.dataset.action=action;actions.append(b);return b;};
    if(item.conflictKey){
      const resolve=async useOld=>{
        let original;
        await navigator.locks.request("reader-batch-plan",async()=>{
          const {snapshot,current}=await storedPlan(id),plans=ReaderBatch.plans(snapshot);
          original=plans.find(p=>p.id===item.keptInPlan&&ReaderBatch.owned(p,snapshot.device,READER_ORIGIN));
          const row=current.items.find(i=>i.key===item.key&&i.conflictKey===item.conflictKey),prior=original?.items.find(i=>i.key===item.conflictKey);
          if(!row||!prior)throw Error("review-changed");
          const job=(snapshot.jobs||[]).find(j=>j.key===prior.key&&j.device===current.device);
          if(useOld){if(!job&&!ReaderBatch.executable(prior))throw Error("review-changed");delete row.conflictKey;row.keptKey=prior.key;}
          else {if(job&&(!job.iid||ReaderBatch.pending(job))||!job&&!ReaderBatch.executable(prior))throw Error("review-changed");
            if(!job){const receipt=await requestReceipt(original,prior);if(receipt.id!==null)throw Error("review-changed");prior.transferredTo=id;}
            delete row.conflictKey;delete row.keptInPlan;}
          const updated=plans.map(p=>p.id===id?current:p);await storage.set({batchPlan:updated[0],batchBacklog:updated.slice(1)});if(plan?.id===id)plan=current;
        });
        await renderTasks();await runQueue(false,true,false,useOld?original:actor,useOld?item.conflictKey:item.key);
      };
      button("keep",L("沿用原任务","Use original task"),()=>resolve(true));
      button("replace",L("按本次设置导入","Use current settings"),()=>resolve(false));return;
    }
    if(!j?.review||j.active)return;
    const r=j.review,{rebind,bound}=ReaderProgress.reviewPolicy(j,r),separate=r.action==="conflict"&&!rebind;
    const fresh=async()=>{
      const {snapshot,current}=await storedPlan(id),row=current.items.find(i=>i.key===item.key);
      const live=snapshot.jobs?.find(j=>j.key===key&&j.device===current.device);
      if(!row||row.skipped||row.cancelled||row.conflictKey||ReaderBatch.jobKey(row)!==key||!live?.review||live.active||live.review.receipt!==r.receipt||
        (ReaderProgress.reviewPolicy(live,live.review).rebind||null)!==(rebind||null))throw Error("review-changed");
      return {row,live,snapshot,current};
    };
    if(separate&&r.targets?.length&&(!j.approval||bound)){
      const label=el("label",L("更新哪一份","Which saved copy to update"),"source-update-target"),select=el("select");
      select.append(new Option(L("选择已存对话…","Choose saved conversation…"),""));
      for(const t of r.targets)if(uuid(t.id))select.append(new Option(ReaderProgress.updateTargetLabel(t,zh),t.id));
      select.dataset.action="target-select";label.append(select);actions.append(label);
      const update=button("target",r.partial?L("追加可用内容","Append available content"):L("追加更新","Append updates"),async()=>{
        const t=r.targets.find(t=>t.id===select.value);if(!t){select.focus();return;}
        await fresh();await command(key,"target",{target:t.id,proof:t.proof,receipt:r.receipt,accept_partial:r.partial,accept_share:r.live_share},actor);await renderTasks();
      });
      update.disabled=true;select.onchange=()=>{update.disabled=!select.value;};
    }
    if(!j.approval||bound)button("review",separate?L("另存一份","Save a separate copy"):r.partial?L("保存可用内容","Save available content"):
      r.live_share?L("追加到实时分享","Append to live share"):L("保存","Save"),async()=>{
      await fresh();await command(key,"check",{decision:{receipt:r.receipt,accept_partial:r.partial,accept_share:r.live_share,separate,...(rebind?{rebind}:{})}},actor);await renderTasks();
    });
    if(uuid(r.conversation_id)){const a=el("a",L("查看原件","View original"));a.href=READER_ORIGIN+"/conversations/"+r.conversation_id;a.target="_blank";a.rel="noopener noreferrer";a.dataset.action="source";actions.append(a);}
    button("skip",L("跳过","Skip; keep original"),async()=>{
      await navigator.locks.request("reader-local-"+key,()=>navigator.locks.request("reader-batch-plan",()=>navigator.locks.request("reader-jobs",async()=>{
        const {row,live,snapshot,current}=await fresh();row.skipped=true;
        // Retain the server job, but never run a prior approval after Skip.
        const disarm=!!(live.approval||live.approvedReview||live.targetChoice);
        if(disarm)Object.assign(live,{approval:null,approvedReview:null,targetChoice:null,skipApproval:true});
        await storage.set({...ReaderBatch.patchPlan(snapshot,current),...(disarm?{jobs:snapshot.jobs}:{})});
        if(plan?.id===id)plan=current;
      })));
      await renderTasks();
    });
  }
  async function renderTasks(){
    const generation=++taskEpoch;
    updateWorkspace();
    if(selectionModel)await patchRows();if(!tasksOpen||!plan)return;const id=plan.id,snapshot=await storage.get(["device","jobs","batchPlan","batchBacklog"]),{device:d,jobs=[]}=snapshot;
    if(generation!==taskEpoch||!tasksOpen||plan?.id!==id||!globalThis.document)return;plan=ReaderBatch.plans(snapshot).find(p=>p.id===id)||plan;
    if(!ReaderBatch.owned(plan,d,READER_ORIGIN)){stop=true;ownerChanged=true;$("task-rows").replaceChildren();throw Error("owner-changed");}
    const byKey=new Map(jobs.filter(j=>j.device===plan.device).map(j=>[j.key,ReaderProgress.effectiveJob(j,jobs)]));
    const category=i=>{
      const j=byKey.get(ReaderBatch.jobKey(i));if(i.skipped||i.cancelled)return "done";if(i.conflictKey)return "review";if(["cancelled","result-unavailable"].includes(j?.phase))return "done";
      if(j?.review)return "review";
      if(j?.phase==="done")return j.partial||j.result?.completeness!=="complete"?"attention":"done";
      return !j||j.active||ReaderProgress.scheduledCheck(j)||j.phase==="source-starting"?"waiting":"attention";
    };
    const complete=plan.items.filter(i=>!i.skipped&&!i.cancelled&&byKey.get(ReaderBatch.jobKey(i))?.phase==="done").length,accepted=plan.items.filter(i=>byKey.get(ReaderBatch.jobKey(i))?.iid).length;
    const skipped=plan.items.filter(i=>i.skipped).length;
    $("task-summary").textContent=L(`已完成 ${complete}/${plan.items.length} · Reader 已接收 ${accepted} 条`,`Completed ${complete}/${plan.items.length} · Reader received ${accepted}`)+
      (skipped?L(` · 跳过 ${skipped} 条`,` · Skipped ${skipped}`):"");
    const filters={all:L("全部","All"),waiting:L("等待／处理中","Waiting / processing"),review:L("待核对","Needs review"),
      attention:L("未完成／部分保存","Incomplete / partial"),done:L("已结束","Finished")};
    for(const [value,name] of Object.entries(filters)){const option=[...$("task-filter").options].find(o=>o.value===value);
      if(option)option.textContent=`${name} (${value==="all"?plan.items.length:plan.items.filter(i=>category(i)===value).length})`;}
    const filter=$("task-filter").value||"all",filtered=plan.items.filter(i=>filter==="all"||category(i)===filter);
    taskPage=Math.min(taskPage,Math.max(0,Math.ceil(filtered.length/50)-1));
    const visible=filtered.slice(taskPage*50,(taskPage+1)*50);
    $("task-prev").disabled=taskPage===0;$("task-next").disabled=(taskPage+1)*50>=filtered.length;
    $("task-prev").hidden=$("task-next").hidden=filtered.length<=50;
    $("task-page-status").textContent=L(`${filtered.length?taskPage*50+1:0}–${taskPage*50+visible.length} / ${filtered.length} 条`,
      `${filtered.length?taskPage*50+1:0}–${taskPage*50+visible.length} of ${filtered.length}`);
    // Preserve focus while polling; rebuild only when the visible state actually changes.
    const signature=JSON.stringify([plan.id,plan.device,plan.user,plan.source,plan.attachments,visible.some(i=>i.keptInPlan)&&running,
      visible.map(i=>[i,plan.projectLabels?.[i.group],byKey.get(ReaderBatch.jobKey(i))])]);
    if($("task-rows").dataset.signature!==signature){
      const old=document.activeElement,key=old?.closest("li")?.dataset.key,action=old?.dataset.action;
      const parent=$("task-rows"),existing=new Map([...parent.children].map(row=>[row.dataset.key,row]));
      const rows=visible.map(item=>{
        const j=byKey.get(ReaderBatch.jobKey(item)),previous=existing.get(item.key);
        const stamp=JSON.stringify([plan.id,plan.device,plan.user,plan.source,plan.attachments,plan.projectLabels?.[item.group],!!item.keptInPlan&&running,item,j]);
        if(previous?._itemSignature===stamp)return previous;
        const li=el("li"),copy=el("div"),actions=el("div",null,"result-actions");li.dataset.key=item.key;li._itemSignature=stamp;
        const label=ReaderRoutes.projectName(plan.projectLabels?.[item.group],item.group.slice(8));
        copy.append(el("div",item.title,"title"),el("div",[label,stateCopy(j,item)].filter(Boolean).join(" · "),"meta"));
        const help=ReaderProgress.failureHelp(j,zh);
        if(help&&!item.cancelled&&!item.skipped&&!item.keptInPlan)copy.append(el("div",help,"meta"));
        const actual=j?.result?.current_project;
        if(actual)copy.append(el("div",L("实际保存位置：","Saved destination: ")+(actual.state==="project"?
          ReaderRoutes.projectName(actual.name,actual.id)||L("项目名称未知","Project name unavailable"):
          actual.state==="unclassified"?L("未分类","Unclassified"):L("项目不可用","Project unavailable")),"meta"));
        if(j?.phase==="done"&&uuid(j.cid)){const a=el("a",L("打开 Reader","Open Reader"));a.href=READER_ORIGIN+"/conversations/"+j.cid;a.target="_blank";a.rel="noopener noreferrer";a.dataset.action="open";actions.append(a);}
        rowDecisions(actions,item,j,plan);
        if(globalThis.ReaderStaging&&(j?.phase==="storage-full"||j?.diagnostic?.code==="STAGING_FOLDER_UNAVAILABLE")){
          const location=btn(L("暂存位置","Staging location"),stagingDialog);location.dataset.action="staging";actions.append(location);
        }
        if(item.keptInPlan){
          const original=btn(L("查看原任务","View original task"),async()=>{
            const d=await current(),plans=ReaderBatch.plans(await storage.get(["batchPlan","batchBacklog"]));
            const p=plans.find(p=>p.id===item.keptInPlan&&ReaderBatch.owned(p,d,READER_ORIGIN)&&p.items.some(i=>i.key===(item.keptKey||item.conflictKey)));
            if(!p)throw Error("original-settled");
            authorizedQueue=null;clearRecovery();plan=p;taskPage=0;$("task-filter").value="all";await renderTasks();await observeTasks([item.keptKey||item.conflictKey]);
          });
          original.disabled=running;original.dataset.action="original";actions.append(original);
        }else if(j&&!j.review&&!j.active&&!ReaderBatch.success(j)&&!item.cancelled&&!item.skipped){
          if(["cancelled","attention","capture-interrupted","source-changed"].includes(j.phase)&&!j.receiptIssue&&j.recoveryAction!=="retry"){
            actions.append(btn(L("重新选择来源","Choose source again"),()=>newImport()));
          }else if(help&&j.recoveryAction==="retry"&&!j.retryRefused&&!j.receiptIssue){
            const resume=btn(L("继续原导入","Resume original import"),async()=>{await command(item.key,"retry");await renderTasks();});
            resume.dataset.action="retry";resume.disabled=running;actions.append(resume);
          }else if(j.packageReady&&!ReaderProgress.scheduledCheck(j)&&j.phase!=="other-transfer"){
            actions.append(btn(L("继续上传","Resume upload"),async()=>{await command(item.key,"check");await renderTasks();}));
          }else if(!ReaderProgress.scheduledCheck(j)&&!isolatedSourceFailure(j.diagnostic)&&!j.packageReady){
          const b=btn(L("重新核对","Check again"),async()=>{await command(item.key,"observe");await renderTasks();});b.dataset.action="check";actions.append(b);}
          if(j.packageReady)actions.append(btn(L("取消未接收的上传","Cancel unreceived upload"),async()=>{await command(item.key,"discard");await renderTasks();}));}
        li._choiceSignature=JSON.stringify([plan.id,plan.device,item,j?.sourceKey,j?.phase,j?.active,j?.review,j?.approval,j?.blockedReceipt]);
        const select=actions.querySelector("select"),prior=previous?.querySelector("select");
        if(select&&prior&&previous._choiceSignature===li._choiceSignature&&[...select.options].some(o=>o.value===prior.value)){
          select.value=prior.value;select.dispatchEvent(new Event("change"));
        }
        li.append(copy,actions);return li;
      });
      const keep=new Set(rows);for(const row of [...parent.children])if(!keep.has(row))row.remove();
      let next=parent.firstElementChild;for(const row of rows){if(row!==next)parent.insertBefore(row,next);next=row.nextElementSibling;}
      parent.dataset.signature=signature;
      if(key&&document.activeElement!==old){
        const row=rows.find(x=>x.dataset.key===key);
        (row?.querySelector(`[data-action="${["review","open","original","target","target-select"].includes(action)?action:"check"}"]`)||
          row?.querySelector("button,a,select")||$("task-filter")).focus({preventScroll:true});
      }
    }
    const unsettled=ReaderBatch.candidates(plan,jobs),unsubmitted=unsettled.some(i=>!byKey.get(ReaderBatch.jobKey(i))?.iid&&!byKey.get(ReaderBatch.jobKey(i))?.packageReady);
    const failed=ReaderBatch.candidates(plan,jobs,true).length>0;
    $("pause-queue").hidden=activeRun!==plan.id;$("pause-queue").disabled=activeRun!==plan.id;
    $("continue-queue").hidden=running||!unsettled.length;$("continue-queue").disabled=running||reading;
    $("retry-failed").hidden=running||!failed;$("retry-failed").disabled=running||reading;
    $("cancel-pending").hidden=!unsubmitted;$("cancel-pending").disabled=running;$("new-import").disabled=running;
    const need=(unsubmitted||failed||plan.items.some(i=>ReaderProgress.canRecapture(byKey.get(ReaderBatch.jobKey(i)))))&&(!source||source.scope!==plan.source.scope);
    $("source-needed").hidden=!need;$("source-needed").textContent=errors["source-needed"];$("resume-file-label").hidden=!need||plan.source.kind!=="archive";
    $("restore-web").hidden=!need||plan.source.kind!=="web";
  }
  async function resumeBox(){
    const d=await current(),snapshot=await storage.get(["batchPlan","batchBacklog"]),plans=ReaderBatch.plans(snapshot).filter(p=>ReaderBatch.owned(p,d,READER_ORIGIN));
    plan=plans.find(p=>p.id===plan?.id)||plans[0]||null;
    const picker=$("retained-plans");picker.hidden=plans.length<2;
    picker.setAttribute("aria-label",L("选择保留的导入计划","Choose retained import plan"));
    picker.replaceChildren(...plans.map((p,i)=>new Option(`${i+1}. ${p.items[0]?.title||"ChatGPT"} (${p.items.length})`,p.id)));if(plan)picker.value=plan.id;
    picker.onchange=()=>{plan=plans.find(p=>p.id===picker.value);updateWorkspace();};
    $("resume-box").hidden=!plan;updateWorkspace();
  }
  $("resume-plan").onclick=()=>work(async()=>{tasksOpen=true;updateWorkspace();await renderTasks();await observeTasks();});
  async function releasePlan(requireSettled){
    await navigator.locks.request("reader-batch-plan",async()=>{
      const {snapshot,current}=await storedPlan(),jobs=snapshot.jobs||[];
      if(current.items.some(i=>!i.cancelled&&!i.skipped&&ReaderBatch.pending(jobs.find(j=>j.key===i.key)))){
        if(requireSettled)throw Error("unfinished-imports");return;
      }
      if(!requireSettled&&current.items.some(i=>ReaderBatch.needsPlan(i,jobs)))return;
      const others=ReaderBatch.plans(snapshot).filter(p=>p.id!==current.id);
      if(others.length)await storage.set({batchPlan:others[0],batchBacklog:others.slice(1)});
      else await storage.remove(["batchPlan","batchBacklog"]);
    });
  }
  $("forget-plan").onclick=()=>work(async()=>{
    if(running||!plan)return;
    await releasePlan(true);plan=null;await resumeBox();
  });
  $("pause-queue").onclick=()=>{if(activeRun!==plan?.id)return;stop=true;authorizedQueue=null;clearRecovery();$("pause-queue").disabled=true;void work(()=>savePlan({userPaused:true}));};
  addEventListener("online",()=>{if(offlineTargets&&!running&&!stop&&plan&&authorizedQueue===plan.id&&source?.scope===plan.source.scope)void work(()=>runQueue());});
  $("task-filter").replaceChildren(...["all","waiting","review","attention","done"].map(v=>new Option(v,v)));
  $("task-filter").onchange=()=>{taskPage=0;work(renderTasks);};
  $("task-prev").textContent=L("上一页","Previous page");$("task-next").textContent=L("下一页","Next page");
  $("task-prev").onclick=()=>{taskPage=Math.max(0,taskPage-1);work(renderTasks);};$("task-next").onclick=()=>{taskPage++;work(renderTasks);};
  $("continue-queue").onclick=()=>work(()=>runQueue());$("retry-failed").onclick=()=>work(()=>runQueue(true));
  $("cancel-pending").onclick=()=>work(async()=>{
    await changeItems((items,jobs)=>items.map(i=>{
      const j=jobs.find(j=>j.key===i.key);return j?.iid||ReaderBatch.pending(j)?i:{...i,cancelled:true};
    }));await renderTasks();
  });
  async function newImport(){await releasePlan(false);plan=null;tasksOpen=false;choosingSource=!source;updateWorkspace();await resumeBox();}
  $("new-import").onclick=()=>work(newImport);
  async function chooseWeb(container,accept,auto=false){
    const n=++sourceRun;let discovery=0;
    const check=()=>{if(n!==sourceRun)throw new DOMException("Cancelled","AbortError");};
    const r=await chrome.runtime.sendMessage({kind:"batch-tabs"});check();if(r?.error)throw Error(r.error);
    const tabs=[...(r?.tabs||[])].sort((a,b)=>Number(b.id===tabHint)-Number(a.id===tabHint));
    const load=async tab=>{check();const choice=++discovery,result=await chrome.runtime.sendMessage({kind:"batch-discover",tab:tab.id});check();
      if(choice!==discovery)throw new DOMException("Cancelled","AbortError");if(result?.error)throw Error(result.error);
      if(!result?.rows)throw Error("source-unavailable");await accept({...result,kind:"web",tab:tab.id});container.hidden=true;};
    container.hidden=false;container.replaceChildren(...tabs.map(tab=>btn((tab.title||"ChatGPT")+(tab.id===tabHint?L(" · 从此标签页打开"," · Opened from this tab"):""),()=>load(tab))));
    const local=tabs.filter(t=>t.sameWindow);let best=(embedded&&tabs.find(t=>t.id===tabHint))||local.find(t=>t.active)||local.find(t=>t.preferred);
    if(!best&&local.length===1)best=local[0];
    if(!best&&local.length>1&&auto){const same=await chrome.runtime.sendMessage({kind:"batch-recent-source",tabs:local.map(t=>t.id)});check();best=local.find(t=>t.id===same?.tab);}
    if(!best&&tabs.length===1)best=tabs[0];
    if(auto&&best){await load(best);return;}
    if(!tabs.length)container.append(btn(L("打开 ChatGPT","Open ChatGPT"),()=>chrome.tabs.create({url:"https://chatgpt.com/"})));
  }
  $("web-source").onclick=()=>work(()=>chooseWeb($("web-tabs"),acceptWeb));
  async function acceptWeb(result){
    ReaderCenterSelection.create({source:result});
    const previous=sourceDirName;sourceDirName=null;readVersion++;bindingRun++;targetRun++;mappings={};mappingScope="";
    source=result;catalogue();if(!source.scope)failure(Error("scope-unverified"));
    if(previous)await releaseDir(previous);
  }
  $("refresh-source").onclick=()=>work(async()=>{
    if(refreshing||source?.kind!=="web")return;
    const before=source,n=++sourceRun;refreshing=true;$("refresh-source").disabled=true;counts();
    $("refresh-status").textContent=L("正在重新核实已发现目录…","Rechecking discovered directory…");
    try{
      const result=await chrome.runtime.sendMessage({kind:"batch-discover",tab:before.tab});
      if(n!==sourceRun||source!==before)throw new DOMException("Cancelled","AbortError");
      if(result?.error)throw Error(result.error);
      const next={...result,kind:"web",tab:before.tab};
      if(!next.scope||next.scope!==before.scope)throw Error("source-changed");
      const changed=selectionModel.refreshSource(next);source=next;sourceBlocked=false;bindingRun++;targetRun++;if(!targetsReady)void work(()=>targets());
      const groups=selectionModel.summary().groups;
      if(!groups.some(g=>g.id===activeGroup))activeGroup="";
      if(!wide.matches&&activeGroup){$("project-query").value="";projectPage=Math.floor(groups.findIndex(g=>g.id===activeGroup)/ReaderCenterSelection.PAGE_SIZE);}
      projectList();selection();
      $("refresh-status").textContent=changed.removedCount?
        L(`已保留 ${changed.retainedCount} 条勾选；${changed.removedCount} 条因不再发现或归属改变而移出，请核对。`,
          `${changed.retainedCount} selections retained; ${changed.removedCount} removed because no longer discovered or membership changed. Review before continuing.`):
        L(`目录已刷新，保留 ${changed.retainedCount} 条勾选；新发现项未自动勾选。`,
          `Directory refreshed; ${changed.retainedCount} selections retained. New discoveries are not selected automatically.`);
    }catch(e){
      if(e.name!=="AbortError"){
        sourceBlocked=true;$("refresh-status").textContent=L("刷新未完成，原目录及勾选保留；核实来源后再继续。","Refresh incomplete. Original directory and selections retained; verify source before continuing.");
      }
      throw e;
    }finally{
      if(n===sourceRun){refreshing=false;$("refresh-source").disabled=false;counts();scheduleNames();}
    }
  });
  $("restore-web").onclick=()=>work(()=>chooseWeb($("resume-web-tabs"),async result=>{
    if(result.scope!==plan.source.scope)throw Error("source-changed");
    await clearSource();source=result;await savePlan({source:{...plan.source,catalog:result.catalog,tab:result.tab}});await renderTasks();
  }));
  ReaderStore.onChanged.addListener((changes,area)=>{
    if(area!=="local")return;
    if(changes.device&&(changes.device.oldValue?.id!==changes.device.newValue?.id||changes.device.oldValue?.user!==changes.device.newValue?.user||changes.device.oldValue?.origin!==changes.device.newValue?.origin)){
      if($("staging-dialog")?.open)$("staging-dialog").close();
      if(managingProjects)closeProjectManager();
      sourceRun++;cancelRefresh();projectDrafts.clear();sourceBindings.clear();mappingScope="";targetsReady=false;
      $("target-mappings").replaceChildren();
      stop=true;ownerChanged=true;if(changes.device.oldValue&&(changes.device.oldValue.user!==changes.device.newValue?.user||changes.device.oldValue.origin!==changes.device.newValue?.origin)){chosen.clear();mappings={};}
      void work(resumeBox);if(tasksOpen)work(renderTasks);work(()=>targets());if(selectionModel)selection();}
    if(changes.batchMappings&&source?.scope&&device&&!submitting){
      const mine=xs=>xs?.find(m=>m.origin===READER_ORIGIN&&m.user===device.user&&m.source===source.scope)?.targets||{};
      const before=rememberedTargets(mine(changes.batchMappings.oldValue)),after=rememberedTargets(mine(changes.batchMappings.newValue));let different=false;
      for(const key of new Set([...Object.keys(before),...Object.keys(after)]))if(before[key]!==after[key]&&(!Object.hasOwn(mappings,key)||mappings[key]===before[key]||(mappings[key]||null)===(before[key]||null))){
        if(Object.hasOwn(after,key))mappings[key]=after[key];else delete mappings[key];different=true;}
      if(different&&selectionModel&&targetsReady)renderTargets();}
    if(selectionModel&&(changes.jobs||changes.batchPlan||changes.batchBacklog||changes.device))queueRows();
    if(changes.jobs){if(tasksOpen)work(renderTasks);scheduleRecovery(changes.jobs.newValue||[]);}
  });
  addEventListener("pagehide",()=>{closed=true;clearTimeout(rowsTimer);stop=true;authorizedQueue=null;clearTimeout(recoveryTimer);sourceRun++;readVersion++;nameRequest++;clearTimeout(nameTimer);clearInterval(pairTimer);clearInterval(taskTimer);
    const previous=sourceDirName;sourceDirName=null;void releaseDir(previous);
  });
  if(stagingRequested&&globalThis.ReaderStaging)work(stagingDialog);
  updateWorkspace();work(resumeBox);work(async()=>{await targets();if(!device&&ReaderClient.pair)await pairing("status");});
  work(async()=>{try{await chooseWeb($("web-tabs"),acceptWeb,true);}finally{sourceStarting=false;if(!closed)updateWorkspace();}});
  taskTimer=setInterval(()=>{if(tasksOpen&&!running)work(renderTasks);},3000);
})();
