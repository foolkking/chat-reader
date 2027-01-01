// Completion, transport progress and completeness are different facts.
function policyText(p){
  if(!p)return "";
  return [p.attachments==="include"?L("包含附件文件","Includes attachment files"):L("仅附件信息","Attachment metadata only"),
    p.continuation==="auto"?L("自动纳入接续信息","Includes available continuation"):L("不含接续信息","No continuation"),
    L("可含个人批注和笔记","May include personal notes")].join(" · ");
}
function jobLabel(j){
  if(j.phase==="superseded")return L("未重复提交，已核对原任务","Original task checked; not submitted again");
  if(j.recoveryAction==="manual-resume")return L("Reader 已暂停，原文件已保留","Paused in Reader; the original file is retained");
  if(j.receiptIssue?.category==="permission"||j.phase==="access-denied")return L("Reader 未允许此操作，请核对账户权限","Reader has not allowed this action. Check account permissions.");
  if(j.receiptIssue)return j.receiptIssue.category==="auth"?L("连接 Reader 后可继续","Reconnect to Reader to continue"):L("等待 Reader 确认结果","Waiting for Reader to confirm");
  if(ReaderProgress.scheduledCheck(j))return L("等待自动核对收据","Receipt check scheduled");
  const reason=ReaderProgress.failureLabel(j,zh);
  if(reason)return reason;
  if(j.active){const measured=j.serverUnits?ReaderProgress.batchText(j,zh):ReaderProgress.currentText(j,zh);if(measured)return measured;}
  const r=j.result;
  if(j.mode==="append"&&j.phase==="append-ready")return L("所选消息已接收 · 在 Reader 选择目标","Selected messages received · choose a destination in Reader");
  if(j.mode==="append"&&j.phase==="append-complete"){
    const r=j.appendResult;
    return r?(r.created?L(`已新建对话 · ${r.added} 条消息`,`Conversation created · ${r.added} message${r.added===1?"":"s"}`):
      L(`已追加 ${r.added} 条 · 跳过 ${r.skipped} 条`,`Appended ${r.added} · skipped ${r.skipped}`))+
      (r.partial||incomplete(j)?L(" · 部分内容"," · partial content"):""):L("追加已处理 · 无结果明细","Append processed · no outcome details");
  }
  if(j.mode==="append"&&j.phase==="append-attention")return L("追加需要核对","Append needs attention");
  if(j.phase==="done"){
    if(r?.completeness==="partial"||j.partial||Object.values(j.losses||{}).some(Number))return L("部分已保存","Partially saved");
    if(!r||r.completeness!=="complete")return L("已处理，完整性待核对","Processed · completeness unverified");
    return {created:L("已新建对话","Conversation saved"),unchanged:L("已存在，未作更改","Already saved · no changes"),
      appended:L(`已追加 ${r.added_messages} 条消息`,`${r.added_messages} new message${r.added_messages===1?"":"s"} appended`),
      separate_copy:L("已另存副本，原件未改","Copy saved · original unchanged")}[r.action]||L("已处理，请在 Reader 核对","Processed · check in Reader");
  }
  return {"source-starting":L("正在准备读取","Preparing to read"),"waiting-reader":L("等待 Reader 处理","Waiting for Reader"),
    reading:L("正在读取当前对话","Reading conversation"),uploading:L("正在上传","Uploading"),received:L("已接收，等待处理","Received · waiting"),
    processing:L("正在保存…","Saving…"),queued:L("正在保存…","Saving…"),"resource-wait":L("已接收，等待可用内存","Received · waiting for memory"),
    review:L("保存前需确认","Review before saving"),"capture-interrupted":L("读取中断，未发送","Capture interrupted · not sent"),
    "storage-full":L("本机暂存空间不足，未发送","Local staging full · not sent"),"capture-limit":L("旧版采集限制，请更新插件后重试","Previous capture limit · update the extension and retry"),"upload-unknown":L("上传结果待核对","Upload receipt unconfirmed"),
    "upload-paused":L("上传暂停，可以继续","Upload paused · resume available"),
    "instance-limit":L("超过此 Reader 的导入配额","Reader import allowance exceeded"),
    "server-storage":L("Reader 空间不足，导入包已保留","Reader storage full · package retained"),
    "other-transfer":L("已排队，上一项上传后继续","Queued behind another upload"),
    "upload-rejected":L("上传被拒绝，未导入","Upload rejected · not saved"),reconnect:L("请重新连接 Reader","Reconnect to Reader"),
    attention:L("上次未能导入","Last import did not finish"),cancelled:L("上次导入已取消","Last import cancelled"),
    "result-unavailable":L("已处理，原对话不可用","Processed · conversation unavailable"),check:L("状态待核对","Status unconfirmed")}[j.phase]||L("等待处理","Pending");
}
function incomplete(j){return j.result?.completeness==="partial"||j.appendResult?.partial===true||j.delivery?.partial===true||j.partial||Object.values(j.losses||{}).some(Number);}
const jobTime=j=>j.changedAt||j.settledAt||j.finishedAt||j.startedAt||0;
const working=j=>j.active||ReaderProgress.scheduledCheck(j)||["source-starting","waiting-reader","other-transfer"].includes(j.phase);
function warn(j){
  if(j.receiptIssue||j.review)return true;
  if(working(j))return false;
  if(j.phase==="done")return incomplete(j)||j.result?.completeness!=="complete";
  if(j.phase==="append-complete")return incomplete(j)||!j.appendResult;
  return !["superseded","cancelled","append-ready"].includes(j.phase);
}
const mustResolve=j=>ReaderProgress.holdsSource(j)&&!j.replacedBy;
const taskClock=new Intl.DateTimeFormat("en-GB",{hour:"2-digit",minute:"2-digit"});
function boxFor(copy,iconName,tone,key,j,context){
  const box=node("details","job"),sum=node("summary"),body=node("div","job-body"),text=node("span","job-copy");
  box.dataset.key=key;box.dataset.tone=tone;box._stamp=taskStamp(j);
  text.append(node("span","job-label",copy));
  const at=new Date(jobTime(j)),meta=node("span","job-meta");
  if(+at>0){
    const clock=taskClock.format(at);
    const stamp=node("time","",at.toDateString()===new Date().toDateString()?clock:`${at.getMonth()+1}/${at.getDate()} ${clock}`);
    stamp.dateTime=at.toISOString();stamp.title=at.toLocaleString();meta.append(stamp);
  }
  if(context){const subject=node("span","job-subject",context);subject.title=context;meta.append(subject);}
  if(meta.childElementCount)text.append(meta);
  sum.append(glyph(iconName),text,glyph("chevron"));box.append(sum,body);return {box,body};
}
function lossText(loss){
  const out=[];for(const [k,cn,en] of [["files","文件提示","file warnings"],["interactions","交互","interactions"],["links","外链","links"]]){
    if(loss?.[k]>0)out.push(L(`${cn} ${loss[k]}`,`${loss[k]} ${en}`));}
  return out.join(" · ");
}
function taskBox(j){
  const r=j.result,current=r?.current_project,where=current?projectName(current):"";
  const tone=j.replacedBy||["cancelled","superseded"].includes(j.phase)?"plain":warn(j)||j.phase==="append-ready"?"warning":working(j)?"running":"success";
  const {box,body}=boxFor(jobLabel(j),tone==="warning"?"warning":tone==="success"?"ok":"clock",tone,j.key,j,[j.title,where].filter(Boolean).join(" · "));
  if(j.phase==="superseded"){body.append(node("p","",L("请查看原任务的处理结果。","See the original task for its result.")));return box;}
  if(j.replacedBy){body.append(node("p","",L("已另行重新读取，原任务保留在历史中。","A new capture was started. This is the original task.")));return box;}
  const help=ReaderProgress.failureHelp(j,zh);
  if(help)body.append(node("p","",help));
  if(j.phase==="storage-full"||j.diagnostic?.code==="STAGING_FOLDER_UNAVAILABLE"){
    body.append(node("p","",j.phase==="storage-full"?L("可选择空间更大的本机文件夹，再从原对话重试。","Choose a local folder with more space, then retry from the source."):
      L("请重新授权原暂存文件夹。","Allow access to the original staging folder again.")));
    body.append(btn(L("暂存位置","Staging location"),()=>chrome.tabs.create({url:chrome.runtime.getURL("center.html#storage")})));
  }
  if(j.receiptIssue){
    const auth=j.receiptIssue.category==="auth";
    body.append(btn(auth?L("核对 Reader 授权","Check Reader access"):L("重新核对","Check again"),
      auth?async()=>{await session();await chrome.tabs.create({url:READER_ORIGIN+"/extension/devices"});}:()=>cmd({op:"observe",key:j.key})));
  }else if(j.packageReady&&!j.active){
    if(!ReaderProgress.scheduledCheck(j)&&!["other-transfer","source-changed"].includes(j.phase))body.append(btn(L("继续上传","Resume upload"),()=>cmd({op:"check",key:j.key})));
    body.append(btn(L("取消未接收的上传","Cancel unreceived upload"),()=>cmd({op:"discard",key:j.key})));
  }else
  if(j.mode==="append"&&uuid(j.iid)&&["append-ready","append-attention","append-complete"].includes(j.phase)&&j.diagnostic?.code!=="IMPORT_SOURCE_EXPIRED"){
    body.append(btn(j.phase==="append-complete"?L("查看导入结果","View import result"):L("在 Reader 核对","Review in Reader"),async()=>{
      await session();const {jobs=[],device:current}=await storage.get(["jobs","device"]);
      if(current?.id!==j.device||!jobs.some(x=>x.key===j.key&&x.device===current.id&&x.mode==="append"&&x.iid===j.iid))throw Error(L("设备已切换","Device changed"));
      await chrome.tabs.create({url:READER_ORIGIN+"/append-imports/"+j.iid});
    }));
    if(j.phase!=="append-complete")body.append(btn(L("核对任务状态","Check task status"),()=>cmd({op:"observe",key:j.key})));
  }else if(j.phase==="done"&&j.cid){
    if(incomplete(j))body.append(node("p","",L("只存入了可用内容。","Only available content was saved.")+
      (lossText(j.losses)?" "+lossText(j.losses):"")+" "+L("可从原页面重新检查。","You can check again on the source page.")));
    if(r&&incomplete(j)){
      const action={created:L("已新建对话","New conversation"),unchanged:L("原件未改","Original unchanged"),
        appended:L(`已追加 ${r.added_messages} 条消息`,`${r.added_messages} messages appended`),separate_copy:L("已另存副本","Saved as a copy")}[r.action];
      if(action)body.append(node("p","",action));
    }
    if(r?.saved_project&&current&&JSON.stringify(r.saved_project)!==JSON.stringify(current))
      body.append(node("p","",L("保存时：","Saved to: ")+projectName(r.saved_project)+L("；现在："," · Now: ")+where));
    body.append(link(L("打开 Reader 对话","Open conversation in Reader"),j.cid));
  }else if(j.review){
    const v=j.review,policy=ReaderProgress.reviewPolicy(j,v),separate=v.action==="conflict"&&!policy.rebind;
    const reasons=ReaderProgress.reviewReasons(j,zh);if(reasons.length)body.append(node("p","",reasons.join(" · ")));
    if(v.conversation_id)body.append(link(L("查看原件","View original"),v.conversation_id));
    if(separate&&v.targets?.length&&(!j.approval||policy.bound)){
      const label=node("label","source-update-target",L("更新哪一份","Which saved copy to update")),select=node("select");
      select.append(new Option(L("选择已存对话…","Choose saved conversation…"),""));
      for(const t of v.targets)if(uuid(t.id))select.append(new Option(ReaderProgress.updateTargetLabel(t,zh),t.id));
      label.append(select);body.append(label);
      const update=btn(v.partial?L("追加可用内容","Append available content"):L("追加更新","Append updates"),()=>{
        const t=v.targets.find(t=>t.id===select.value);if(!t)return;
        return cmd({op:"target",key:j.key,target:t.id,proof:t.proof,receipt:v.receipt,accept_partial:v.partial,accept_share:v.live_share});
      });update.disabled=true;select.onchange=()=>{update.disabled=!select.value;};body.append(update);
    }
    if(!j.approval||policy.bound)body.append(btn(separate?L("另存一份","Save separate copy"):v.partial?L("保存可用内容","Save available content"):L("确认保存","Confirm save"),
      ()=>cmd({op:"check",key:j.key,decision:{...policy.decision,accept_partial:v.partial,accept_share:v.live_share,separate}})));
  }else if(j.diagnostic?.code==="IMPORT_SOURCE_EXPIRED"||
    ["storage-full","capture-interrupted","upload-rejected","capture-limit","attention","cancelled"].includes(j.phase)&&!["retry","manual-resume"].includes(j.recoveryAction)){
    const path=j.sourcePath;
    if(!help&&j.phase!=="storage-full"&&j.diagnostic?.recovery==="free_storage")body.append(node("p","",L("请先释放浏览器本机空间。","Free local browser storage first.")));
    else if(j.diagnostic?.code==="READER_PACKAGE_INVALID")body.append(node("p","",L("此包不能导入，请重新选择来源。","This package cannot be imported. Choose the source again.")));
    if(path&&/^\/(?:g\/[\w-]+\/)?c\/[\w-]{1,128}\/?$/.test(path))body.append(btn(L("返回原对话","Open original conversation"),async()=>{await session();await chrome.tabs.create({url:"https://chatgpt.com"+path});}));
    else body.append(btn(L("重新选择来源","Choose source again"),()=>chrome.runtime.sendMessage({kind:"open-center"})));
  }else if(j.phase==="reconnect"){body.append(btn(L("打开设置","Open settings"),()=>settings($("history").open?$("history-link"):$("jobs").querySelector("summary"))));}
  else if(j.phase==="result-unavailable")body.append(node("p","",L("请在 Reader 中检查原对话是否已移除。","Check in Reader whether the original conversation was removed.")));
  else if(!working(j)){
    const recovery=ReaderProgress.diagnostic(j.diagnostic)?.recovery;
    if((recovery==="retry_existing"||["retry","manual-resume"].includes(j.recoveryAction))&&caps.import_retry&&j.mode!=="append")
      body.append(btn(L("继续原导入","Resume original import"),()=>cmd({op:"retry",key:j.key})));
    else body.append(btn(L("重新核对","Check again"),()=>cmd({op:"observe",key:j.key})));
  }
  else body.append(node("p","",["source-starting","reading"].includes(j.phase)?L("请保留来源标签页，正在读取正文和附件。","Keep the source tab open while messages and files are read."):L("可以关闭资料库，任务会继续。","You can close the library; the task continues.")));
  return box;
}
function exportBox(ex){
  const ready=ex.delivery?.partial?L("上下文包已生成 · 部分附件未包含","Context package ready · some files missing"):L("上下文包已生成","Context package ready");
  const {box,body}=boxFor(ex.aid?ready:ex.id?L("正在生成上下文包","Preparing context package"):L("导出请求待核对","Check export request"),
    "download",incomplete(ex)?"warning":ex.aid?"success":ex.id?"running":"warning","export",ex);
  if(ex.policy)body.append(node("p","",policyText(ex.policy)));
  if(ex.aid){
    const d=ex.delivery;
    if(d)body.append(node("p","",L(`实际附件文件 ${d.files} 个`,`${d.files} files included`)+(d.partial?L("（部分未包含）"," (some not included)"):"")+" · "+
      ([d.current?"Current":"",d.index?"Index":""].filter(Boolean).join(" + ")||(d.continuation==="unavailable"?L("交接文件不可用","Handoff unavailable"):L("未含交接文件","No handoff files")))));
    body.append(btn(L("下载上下文包","Download context package"),()=>download(ex.aid)));
    if(caps.context_settings)body.append(btn(L("下载接续 Skill","Download acquisition Skill"),()=>cmd({op:"skill",aid:ex.aid,locale:zh?"zh-CN":"en"})));
  }
  else if(!ex.id)body.append(btn(L("核对导出请求","Check export request"),()=>startExport(ex.cid)));
  else if(!ex.policy)body.append(node("p","",L("准备好后会自动下载。","The download starts when the package is ready.")));
  return box;
}
// Hiding a completed receipt changes presentation only. The host, upload
// recovery and source lookup still need the original job and its key.
const taskStamp=j=>`${j.key}:${jobTime(j)}:${j.phase||j.aid||j.id||"export"}`;
const canFold=j=>!j.phase?!!j.aid:
  (["done","append-complete","cancelled","superseded","result-unavailable","capture-interrupted","capture-limit","upload-rejected","storage-full"].includes(j.phase)||
    ["attention","append-attention"].includes(j.phase)&&!j.recoveryAction)&&
  !working(j)&&!j.packageReady&&!j.review&&!j.receiptIssue&&!ReaderProgress.holdsSource(j);
const canDismiss=j=>!j.phase?!!j.aid:!mustResolve(j)&&!working(j)&&j.phase!=="append-ready";
async function markTask(item,place,owner){
  await navigator.locks.request("reader-device",async()=>{
    const field=place==="jobs"?"seenWarnings":"hiddenTasks";
    const {jobs=[],exportJob,[field]:marks=[]}=await storage.get(["jobs","exportJob",field]);
    await session(owner);
    const current=[...jobs,exportJob].filter(j=>j?.device===owner.id);
    const stamp=taskStamp(item),match=current.find(j=>taskStamp(j)===stamp);
    if(!match||!(place==="jobs"?canDismiss(match):canFold(match)))return;
    const valid=new Set(current.flatMap(j=>[j.key,`${j.key}:${jobTime(j)}`,taskStamp(j)]));
    const next=marks.filter(k=>valid.has(k)&&k!==stamp);
    if(place!=="folded")next.push(stamp);
    await storage.set({[field]:next});
  });
}
function rowControl(row,item,place){
  if(!(place==="jobs"?canDismiss(item):canFold(item)))return;
  const owner=device,restore=place==="folded";
  const action=restore?L("恢复到最近任务","Restore to recent tasks"):place==="jobs"?L("收起提醒","Dismiss notice"):L("从最近任务收起","Hide from recent tasks");
  const b=btn("",()=>markTask(item,place,owner),"icon job-dismiss");
  icon(b,restore?"back":"close",action+" · "+(item.title||row.querySelector(".job-label").textContent));
  row.append(b);
}
function updateBoxes(el,items,make,signature,keyFor){
  if(el._signature===signature)return;
  const existing=new Map([...el.children].map(row=>[row.firstElementChild.dataset.key,row]));
  const prev=document.activeElement,owned=el.contains(prev),key=owned&&prev.closest(".job-row")?.firstElementChild.dataset.key;
  const rows=items.map(item=>{
    const priorRow=existing.get(keyFor(item)),old=priorRow?.firstElementChild,stamp=JSON.stringify([item,caps.import_retry,caps.context_settings]);
    if(old?._itemSignature===stamp)return priorRow;
    const box=make(item);box._itemSignature=stamp;box.open=old?.open||false;
    // Poll bookkeeping is not a new decision. A changed receipt, target proof,
    // approval or owner is: never carry a selected target across that boundary.
    box._choiceSignature=JSON.stringify([item.device,item.mode,item.sourceKey,item.phase,item.active,item.review,item.approval,item.blockedReceipt]);
    const select=box.querySelector("select"),prior=old?.querySelector("select");
    if(select&&prior&&old._choiceSignature===box._choiceSignature&&[...select.options].some(o=>o.value===prior.value)){
      select.value=prior.value;select.dispatchEvent(new Event("change"));
    }
    const row=node("div","job-row");row.append(box);rowControl(row,item,el.id);return row;
  });
  const keep=new Set(rows);for(const child of [...el.children])if(!keep.has(child))child.remove();
  // Clear an earlier empty-history message, without detaching retained rows.
  for(const child of [...el.childNodes])if(child.nodeType===Node.TEXT_NODE)child.remove();
  let next=el.firstElementChild;for(const row of rows){if(row!==next)el.insertBefore(row,next);next=row.nextElementSibling;}
  el._signature=signature;
  if(owned&&document.activeElement!==prev){const b=rows.find(v=>v.firstElementChild.dataset.key===key);
    focus((prev.tagName==="SELECT"?b?.querySelector("select"):null)||b?.querySelector("summary")||
      (el.id==="jobs"?$("history-link"):$("history").querySelector(".dismiss")));}
}
const noticeLifetime={warning:24*60*60*1000,success:60*1000};
let jobsRender=0,noticeTimer,lastAnnouncement;
function resetJobs(){
  jobsRender++;clearTimeout(noticeTimer);lastAnnouncement=null;
  if($("history").open)$("history").close();
  for(const id of ["jobs","past","folded"]){$(id).replaceChildren();delete $(id)._signature;}
  $("hidden-tasks").open=false;$("hidden-tasks").hidden=$("library-bar").hidden=$("task-count").hidden=true;
  $("task-status").textContent=$("task-count").textContent="";
  label($("history-link"),$("history-heading").textContent);
}
// Review takes precedence over progress. Recent outcomes are temporary;
// polling an unchanged receipt must not bring a dismissed notice back.
function noticeKind(j,ex,seen){
  if(j.replacedBy||["superseded","cancelled"].includes(j.phase))return;
  if(j===ex&&!j.aid)return j.id?"running":"action";
  if(j.review||j.receiptIssue||j.phase==="append-ready")return "action";
  if(working(j))return "running";
  if(mustResolve(j))return "action";
  if(seen.has(j.key)||seen.has(`${j.key}:${jobTime(j)}`)||seen.has(taskStamp(j)))return;
  if(j===ex)return incomplete(j)?"warning":"success";
  if(["done","append-complete"].includes(j.phase))return warn(j)?"warning":"success";
  if(["attention","capture-interrupted","append-attention","result-unavailable"].includes(j.phase)&&!j.recoveryAction)return "warning";
  return "action";
}
function renderNotice(items,ex,seen,update){
  clearTimeout(noticeTimer);
  const now=Date.now(),pending=[],running=[],warnings=[],successes=[],jobs=$("jobs");
  const open=jobs.querySelector("details[open]"),reading=open||jobs.contains(document.activeElement)&&jobs.querySelector("details");
  let expiry=Infinity;
  for(const j of items){
    const kind=noticeKind(j,ex,seen);
    if(kind==="action")pending.push(j);
    if(kind==="running")running.push(j);
    if(kind==="warning"||kind==="success"){
      const until=jobTime(j)+noticeLifetime[kind];
      if(until<=now&&reading?._stamp!==taskStamp(j))continue;
      if(until>now)expiry=Math.min(expiry,until);
      (kind==="warning"?warnings:successes).push(j);
    }
  }
  const count=pending.length+warnings.length,badge=$("task-count");
  badge.hidden=!count;badge.textContent=count>99?"99+":count?String(count):"";
  label($("history-link"),[$("history-heading").textContent,
    count&&L(`${count} 项待处理`,`${count} ${count===1?"needs":"need"} attention`),
    running.length&&L(`${running.length} 项进行中`,`${running.length} in progress`)].filter(Boolean).join(" · "));
  // Keep a decision in progress in place even if another tab starts a job.
  const top=pending.find(j=>j.key===open?.dataset.key)||pending[0]||running[0]||warnings[0]||successes[0];
  update(jobs,top?[top]:[]);
  const announcement=top&&[top.key,top.phase,top===ex&&!!ex.aid,count,running.length].join(":");
  if(announcement!==lastAnnouncement){
    lastAnnouncement=announcement;
    $("task-status").textContent=jobs.querySelector(".job-label")?.textContent||"";
  }
  if(Number.isFinite(expiry))noticeTimer=setTimeout(()=>renderJobs().catch(showError),Math.min(expiry-now+1,noticeLifetime.warning));
}
async function renderJobs(history=false){
  const seq=++jobsRender,owner=device;
  const {jobs=[],exportJob,seenWarnings=[],hiddenTasks=[]}=await storage.get(["jobs","exportJob","seenWarnings","hiddenTasks"]);
  if(!sameOwner(owner,device)||seq!==jobsRender)return;
  const ex=exportJob?.device===device.id?exportJob:null;
  const all=[...jobs.filter(j=>j.device===device.id).reverse(),...(ex?[ex]:[])].sort((a,b)=>jobTime(b)-jobTime(a));
  const hidden=new Set(hiddenTasks),visible=[],folded=[];
  for(const j of all)(hidden.has(taskStamp(j))&&canFold(j)?folded:visible).push(j);
  const make=j=>j===ex?exportBox(j):taskBox(j),keyFor=j=>j===ex?"export":j.key;
  const update=(el,items)=>updateBoxes(el,items,make,JSON.stringify([items,caps.import_retry,caps.context_settings]),keyFor);
  renderNotice(visible,ex,new Set(seenWarnings),update);
  if(history||$("history").open){
    update($("past"),visible);update($("folded"),folded);
    if(!all.length)$("past").textContent=L("还没有任务。","No tasks yet.");
    else if(!visible.length)$("past").textContent="";
    const group=$("hidden-tasks");group.hidden=!folded.length;
    if(group.hidden)group.open=false;
    group.querySelector("summary").textContent=L(`已收起 (${folded.length})`,`Hidden (${folded.length})`);
    const list=$("history-list");
    if(list.hidden){
      $("history-status").hidden=true;list.hidden=false;
      list.scrollTop=0; // Reopen at the newest tasks, never jump during live updates.
    }
  }
}
