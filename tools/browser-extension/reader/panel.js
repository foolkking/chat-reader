/* Native Reader client: catalog metadata only; the Reader webpage owns the document and its files. */
const $=id=>document.getElementById(id), zh=navigator.language.startsWith("zh"), L=(cn,en)=>zh?cn:en,loc=L;
const storage=ReaderStore.local, glyph=ReaderGlyph, uuid=s=>typeof s==="string"&&/^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i.test(s);
const node=(tag,cls,txt)=>{const x=document.createElement(tag);if(cls)x.className=cls;if(txt!=null)x.textContent=txt;return x;};
const label=(el,copy)=>{el.title=copy;el.setAttribute("aria-label",copy);};
const icon=(el,name,copy)=>{el.replaceChildren(glyph(name));label(el,copy);};
const opt=(value,title)=>new Option(title,value);
let device,projects=[],caps={},epoch=0,bootEpoch=0,next=0,timer,composing=false,menuOwner,settingsOwner,catalogController;
let surfaceActive=true,refreshTimer,refreshNeeded=false,preferences=null,preferencesRun=0;
const pendingRows=new Set();
const rowSignatures=new WeakMap();
const rowSignature=item=>JSON.stringify([item,$("filter").value,projects.find(p=>p.id===item.project_id)?.name,new Date().toDateString()]);
const setText=(id,cn,en)=>$(id).textContent=L(cn,en);
document.documentElement.lang=zh?"zh-CN":"en";
document.querySelectorAll("[data-glyph]").forEach(x=>x.append(glyph(x.dataset.glyph)));
icon($("settings-label"),"settings",L("设置","Settings"));icon($("find"),"search",L("搜索","Search"));
document.querySelectorAll(".dismiss").forEach(b=>{icon(b,"close",L("关闭","Close"));b.onclick=()=>b.closest("dialog").close();});
setText("connect","连接 Reader","Connect to Reader");setText("settings-heading","设置","Settings");
setText("auth-heading","连接与授权","Connection and access");setText("import-heading","导入到 Reader","Save to Reader");
setText("ai-heading","交给 AI","For AI");setText("ai-files-copy","包含可导出的附件原文件","Include available original files");
setText("ai-handoff-copy","包含已保存的 Current 和 Index","Include available Current and Index");setText("ai-save","保存账号预设","Save account preset");
setText("text-only-copy","仅保存正文（不下载附件）","Save text only (do not download files)");
setText("manage-devices","管理已授权设备","Manage authorized devices");setText("pair-reader","在 Reader 核对并授权","Review in Reader");
setText("pair-help","在 Reader 的账号安全 → 浏览器插件中输入短码。10 分钟有效。","Enter the code in Reader → Account security → Browser extensions. Valid for 10 minutes.");
setText("pair-cancel","取消配对","Cancel pairing");setText("import-center","导入","Import");
$("import-center").onclick=()=>chrome.runtime.sendMessage({kind:"open-center"});
setText("history-heading","最近任务","Recent tasks");label($("history-link"),$("history-heading").textContent);
setText("disconnect","断开此设备","Disconnect this device");setText("target-label","新对话保存到","Save new conversations to");
setText("share-label-copy","在 ChatGPT 页内显示此项目名称","Show this project name on the ChatGPT page");
setText("source-lookup-copy","也自动查找其他对话的已存版本（向 Reader 发送对话标识）","Also check other chats for saved versions (send their IDs to Reader)");
setText("choose","保存设置","Save preferences");setText("destination-needed","选择新对话的保存位置","Choose where new conversations are saved");
let editingDevice;
function renderSite(){
  $("manage-devices").href=$("pair-reader").href=READER_ORIGIN+"/extension/devices";
  const button=$("settings-instance"),host=new URL(READER_ORIGIN).host;
  button.textContent=host;
  if(!globalThis.READER_SITES)return;
  button.disabled=false;
  label(button,L(`修改 Reader 域名，当前为 ${host}`,`Edit Reader domain, currently ${host}`));
  $("instance-sites").replaceChildren(...globalThis.READER_SITES.map(site=>opt(new URL(site).host,"")));
}
function closeSiteEditor(){
  editingDevice=undefined;
  $("instance-form").hidden=true;
  $("settings-instance").hidden=false;
  if($("settings").open)$("settings-instance").focus();
}
setText("instance-save","保存","Save");
setText("instance-cancel","取消","Cancel");
$("settings-instance").onclick=()=>{
  editingDevice=device?.id;
  const input=$("instance-input");
  $("settings-instance").hidden=true;$("instance-form").hidden=false;
  input.value=new URL(READER_ORIGIN).host;
  input.setAttribute("aria-label",L("Reader 域名","Reader domain"));
  $("instance-note").textContent=device?L("切换后需重新配对，原设备的本地记录将清除。","Switching clears local device history and requires pairing again."):"";
  input.focus();input.select();
};
$("instance-cancel").onclick=closeSiteEditor;
$("instance-form").onkeydown=e=>{
  if(e.key==="Escape"&&!e.isComposing){e.preventDefault();e.stopPropagation();if(!$("instance-save").disabled)closeSiteEditor();}
};
$("instance-form").onsubmit=async e=>{
  e.preventDefault();
  const button=$("instance-save"),input=$("instance-input");
  if(button.disabled||$("instance-form").hidden)return;
  button.disabled=input.readOnly=$("instance-cancel").disabled=true;
  try{
    if(!await ReaderClient.changeSite(input.value,editingDevice))closeSiteEditor();
  }catch(error){
    $("instance-note").textContent=error.message==="site-busy"
      ? L("请先完成或取消当前配对和任务。","Finish or cancel pairing and pending tasks first.")
      : error.message==="site-invalid"
        ? L("请选择此插件已授权的域名。","Choose a domain allowed by this extension.")
        : L("切换失败，请重新打开插件。","Could not switch. Reopen the extension.");
    input.focus();
  }finally{button.disabled=input.readOnly=$("instance-cancel").disabled=false;}
};
setText("boot-retry","重新读取资料","Retry loading library");
setText("more","加载更多","Load more");
$("q").placeholder=L("搜索对话标题或项目名…","Search titles or projects…");$("q").setAttribute("aria-label",$("q").placeholder);
$("view").setAttribute("aria-label",L("对话视图","Conversation view"));$("filter").setAttribute("aria-label",L("项目筛选","Project filter"));
$("jobs").setAttribute("aria-label",L("任务状态","Task status"));$("row-menu").setAttribute("aria-label",L("对话操作","Conversation actions"));
const announce=message=>{$("announcer").textContent=message;};
function problem(e){
  if(e.status===401)return L("连接 Reader 后可继续。原任务已保留。","Reconnect to Reader to continue. Your tasks are retained.");
  if(e.status===403)return L("Reader 未允许此操作。请核对账号和实例策略。","Reader did not allow this action. Check the account and instance policy.");
  if(e.status===404)return L("Reader 未提供此功能，或资料已不可用。请在 Reader 中核对。","This feature or item is unavailable. Check it in Reader.");
  if(e.status===409)return L("状态或预设已改变。请在 Reader 中核对后重试。","The state or preset changed. Review it in Reader before retrying.");
  if(e.status>=500)return L("Reader 暂时不可用，请稍后重试。","Reader is temporarily unavailable. Try again in a moment.");
  if(e instanceof TypeError)return L("连接不到 Reader。请核对网络和实例地址后重试。","Cannot reach Reader. Check your network and instance address.");
  return L("操作未完成，请重试。","Action not completed. Try again.");
}
function showError(e){
  if(e?.name==="AbortError")return;
  const d=document.querySelector("dialog[open]");let out=$("error");
  if(d){out=d.querySelector(".dialog-error");if(!out){out=node("p","dialog-error");out.setAttribute("role","alert");d.append(out);}}
  out.textContent=problem(e);
}
async function run(b,fn){
  if(b.dataset.pending||b.disabled)return;b.dataset.pending="1";b.setAttribute("aria-busy","true");
  $("error").textContent="";document.querySelectorAll(".dialog-error").forEach(x=>x.textContent="");
  try{await fn();}catch(e){showError(e);}finally{delete b.dataset.pending;b.removeAttribute("aria-busy");}
}
function btn(copy,fn,cls=""){const b=node("button",cls,copy);b.type="button";b.onclick=()=>run(b,fn);return b;}
function link(title,cid,aid=null,files=false){
  if(!uuid(cid)||aid&&!uuid(aid))throw Error("Invalid Reader target");
  const a=node("a","",title);a.href=READER_ORIGIN+"/conversations/"+cid+(files?"?files=open"+(aid?"&attachmentId="+aid:""):"");
  a.target="_blank";a.rel="noopener noreferrer";return a;
}
const sameOwner=(a,b)=>!!a&&!!b&&a.id===b.id&&a.user===b.user&&a.origin===READER_ORIGIN&&b.origin===READER_ORIGIN;
async function session(owner=device){
  const {device:d}=await storage.get("device");
  if(!sameOwner(owner,device)||!sameOwner(owner,d))throw new DOMException("Account changed","AbortError");
}
async function req(path,opts,owner=device){await session(owner);return ReaderClient.request(owner.id,path,opts);}
const json=async(path,opts,owner=device)=>{const value=await (await req(path,opts,owner)).json();await session(owner);return value;};
const cmd=async fields=>{const owner=device;await session(owner);const w=await chrome.runtime.sendMessage({kind:"wake",origin:owner.origin});if(!w?.ok)throw Error("Reader transfer unavailable");
  await session(owner);const r=await chrome.runtime.sendMessage({kind:"panel-host",origin:owner.origin,device:owner.id,...fields});if(!r?.ok)throw Error(r?.error||"Reader task unavailable");};
function dateLabel(value){
  if(!value)return null;
  const d=new Date(/T/.test(value)&&!/(Z|[+-]\d\d:\d\d)$/i.test(value)?value+"Z":value);if(isNaN(+d))return null;
  const now=new Date(),prev=new Date(now);prev.setDate(prev.getDate()-1);
  const text=d.toDateString()===now.toDateString()?L("今天","Today"):d.toDateString()===prev.toDateString()?L("昨天","Yesterday"):
    new Intl.DateTimeFormat(zh?"zh-CN":"en",{...(now.getFullYear()!==d.getFullYear()?{year:"numeric"}:{}),month:"short",day:"numeric"}).format(d);
  const t=node("time","",text);t.dateTime=d.toISOString();t.title=d.toLocaleString();return t;
}
const projectName=s=>s?.state==="unclassified"?L("未分类","Unclassified"):s?.state==="project"?
  ReaderRoutes.projectName(s.name,s.id)||L("项目名称未知","Project name unavailable"):L("项目不可用","Project unavailable");
const pOptions=(f,all)=>{f.replaceChildren(...(all?[opt("",L("所有项目","All projects")),opt("unclassified",L("未分类","Unclassified"))]:[opt("",L("未分类","Unclassified"))]),
  ...projects.filter(p=>!p.default).map((p,i)=>opt(p.id,ReaderRoutes.projectName(p.name,p.id)||L(`名称未知的项目 ${i+1}`,`Unnamed project ${i+1}`))));};
function focus(el){if(el?.isConnected&&!el.hidden)el.focus({preventScroll:true});}
function closeMenu(restore=false){const m=$("row-menu");if(m.matches(":popover-open"))m.hidePopover();menuOwner?.setAttribute("aria-expanded","false");if(restore)focus(menuOwner);}
function positionMenu(){
  const m=$("row-menu");if(!m.matches(":popover-open")||!menuOwner?.isConnected)return;
  const r=menuOwner.getBoundingClientRect(),box=m.getBoundingClientRect();
  m.style.left=Math.max(8,Math.min(innerWidth-box.width-8,r.right-box.width))+"px";
  m.style.top=Math.max(8,Math.min(innerHeight-box.height-8,r.bottom+box.height+8<=innerHeight?r.bottom:r.top-box.height))+"px";
}
async function refreshRow(cid,notice){
  const ownsFocus=notice.contains(document.activeElement);
  await load(true);
  if(ownsFocus&&document.activeElement===document.body)
    focus(document.querySelector(`[data-cid="${cid}"] .row-more`)||$("q"));
}
function menuRow(text,ico,fn){const b=btn(text,fn);b.prepend(glyph(ico));return b;}
function rowPending(b){
  b.disabled=true;b.setAttribute("aria-busy","true");
  const n=node("p","row-notice",L("正在更新…","Updating…"));n.tabIndex=-1;n.setAttribute("role","status");
  b.closest("li").append(n);return n;
}
async function mutateRow(item,trigger,fn){
  const cid=item.id;if(pendingRows.has(cid))return;
  pendingRows.add(cid);closeMenu();focus(rowPending(trigger));
  let failure;try{await fn();}catch(e){failure=e;}finally{pendingRows.delete(cid);if(refreshNeeded)queueRefresh();}
  const notice=document.querySelector(`[data-cid="${cid}"] .row-notice`);
  if(!failure){if(notice)await refreshRow(cid,notice);return;}
  const text=failure.status>=500||failure instanceof TypeError?
    L("操作结果尚未确认。请重新读取列表核对。","The result is unconfirmed. Reload the list to check."):problem(failure);
  if(!notice){$("error").textContent=text;return;}
  notice.closest("li").querySelector(".row-more").removeAttribute("aria-busy");
  notice.classList.add("failed");notice.setAttribute("role","alert");notice.textContent=text;
  // An HTTP or network failure is not proof of a failed write. The only retry
  // offered here reads the authoritative catalog; it never repeats the mutation.
  notice.append(btn(L("重新读取列表","Reload list"),()=>refreshRow(cid,notice),"text-action"));
}
function openMenu(item,b){
  if(b.disabled||pendingRows.has(item.id))return;
  const m=$("row-menu");if(m.matches(":popover-open")&&menuOwner===b){closeMenu(true);return;}
  closeMenu();menuOwner=b;m.replaceChildren();b.setAttribute("aria-expanded","true");
  const cid=item.id,pid=uuid($("filter").value)?$("filter").value:null;
  const exp=menuRow(L("交给 AI · .context.zip","For AI · .context.zip"),"download",()=>{closeMenu(true);return startExport(cid);});
  m.append(exp);const note=node("small","menu-note");m.append(note);
  if(caps.save_receipts)json("context/options").then(s=>{if(note.isConnected){note.textContent=policyText(s);positionMenu();}}).catch(()=>{});
  if(typeof item.pinned==="boolean"){
    const text=pid?(item.pinned?L("取消项目置顶","Unpin in project"):L("项目置顶","Pin in project")):(item.pinned?L("取消全局置顶","Unpin globally"):L("全局置顶","Pin globally"));
    m.append(menuRow(text,"pin",()=>mutateRow(item,b,()=>req(`conversations/${cid}/pin`+(pid?"?project_id="+pid:""),ReaderClient.json("PATCH",{is_pinned:!item.pinned})))));
  }
  m.append(menuRow(L("移到项目…","Move to project…"),"folder",()=>{
    const sel=node("select");label(sel,L("移到项目","Move to project"));pOptions(sel,false);if(item.project_id)sel.value=item.project_id;
    m.replaceChildren(menuRow(L("返回","Back"),"back",()=>{closeMenu();openMenu(item,b);}),sel,
      menuRow(L("移动","Move"),"folder",()=>mutateRow(item,b,()=>req(`conversations/${cid}/project`,ReaderClient.json("PUT",{project_id:sel.value||null})))));
    positionMenu();focus(sel);
  }));
  if(item.attachment_count>0||item.match_kind==="attachment"){
    const a=link(L("在 Reader 查看附件","View files in Reader"),cid,item.match_attachment_id,true);a.prepend(glyph("file"));a.onclick=()=>closeMenu(true);m.append(a);
  }
  m.showPopover();positionMenu();focus(exp);
}
$("row-menu").addEventListener("toggle",()=>{if(menuOwner&&!$("row-menu").matches(":popover-open")){menuOwner.setAttribute("aria-expanded","false");if(refreshNeeded)queueRefresh();}});
$("row-menu").onkeydown=e=>{if(e.key==="Escape"){e.preventDefault();closeMenu(true);} };
addEventListener("resize",positionMenu);addEventListener("scroll",positionMenu,{capture:true,passive:true});
function row(item){
  const li=node("li");li.dataset.cid=item.id;const a=link(null,item.id),copy=node("span","copy"),meta=node("span","meta");
  a.className="row-title";const lead=glyph(item.pinned?"pin":"chat");lead.classList.add("lead");if(item.pinned)lead.classList.add("pinned");
  const title=item.title||L("无标题对话","Untitled conversation"),name=node("span","name");
  name.append(lead,title);if(item.pinned)name.append(node("span","sr",L("（已置顶）"," (pinned)")));copy.append(name,meta);
  const pname=item.project_unavailable?L("项目不可用","Project unavailable"):ReaderRoutes.projectName(item.project_name,item.project_id)||
    (item.project_id?projectName({state:"project",id:item.project_id,name:projects.find(p=>p.id===item.project_id)?.name}):L("未分类","Unclassified"));
  const filter=$("filter").value;
  if(item.project_unavailable||!filter||filter!==(item.project_id||"unclassified")){
    const p=node("span","project",pname);p.title=pname;meta.append(p);
  }
  const t=dateLabel(item.date);if(t){
    if(meta.childElementCount){const dot=node("span","sep","·");dot.setAttribute("aria-hidden","true");meta.append(dot);}
    meta.append(t);t.title=(item.date_kind==="opened"?L("最近打开：","Last opened: "):item.date_kind==="imported"?L("导入：","Imported: "):L("更新：","Updated: "))+t.title;
  }
  if(item.attachment_count>0){const clip=node("span","clip");clip.append(glyph("file"),String(item.attachment_count));label(clip,L(`${item.attachment_count} 个附件`,`${item.attachment_count} attachments`));meta.append(clip);}
  if(item.attachment_match||item.match_kind==="attachment")meta.append(node("span","hit",L("附件匹配","File match")));
  a.append(copy);const b=node("button","icon row-more");icon(b,"more",L("更多：","More: ")+title);b.setAttribute("aria-expanded","false");b.setAttribute("aria-controls","row-menu");b.onclick=()=>openMenu(item,b);li.append(a,b);if(pendingRows.has(item.id))rowPending(b);rowSignatures.set(li,rowSignature(item));return li;
}
function emptyActions(q,filter,view){
  const actions=$("recover"),pinned=view==="pinned";
  const change=(copy,el,value)=>actions.append(btn(copy,()=>{
    el.value=value;focus(q?$("q"):el);return load(true);
  },"text-action"));
  if(pinned)change(L("包含未置顶对话","Include unpinned conversations"),$("view"),"recent");
  if(filter)change(pinned?L("查看全局置顶","View globally pinned"):q?L("搜索所有项目","Search all projects"):L("查看所有项目","View all projects"),$("filter"),"");
  if(q&&!filter&&!pinned)change(L("清空搜索","Clear search"),$("q"),"");
}
async function load(reset,preserve=false){
  if($("library").hidden)return;
  const scroll=$("catalog-scroll"),top=scroll.scrollTop,loaded=next,focused=document.activeElement;
  const focusRow=focused?.closest("[data-cid]")?.dataset.cid,focusClass=focused?.classList.contains("row-more")?".row-more":".row-title";
  const anchor=[...$("rows").children].find(r=>r.offsetTop+r.offsetHeight>=scroll.scrollTop),anchorId=anchor?.dataset.cid,anchorOffset=anchor?anchor.offsetTop-top:0;
  clearTimeout(timer);const n=++epoch,q=$("q").value.trim(),filter=$("filter").value,view=$("view").value||"library",params=new URLSearchParams({offset:String(reset?0:next)});
  catalogController?.abort();catalogController=new AbortController();
  if(q&&!caps.catalog_names){
    $("rows").replaceChildren();$("recover").replaceChildren();$("more").hidden=true;$("rows").removeAttribute("aria-busy");
    $("status").textContent=L("请升级 Reader 以搜索对话标题和项目名。","Update Reader to search titles and project names.");return;
  }
  if(caps.catalog_names)params.set("match","names");
  if(caps.catalog_details)params.set("view",view);if(q)params.set("q",q);if(uuid(filter))params.set("project_id",filter);else if(filter==="unclassified")params.set("scope",filter);
  if(reset){closeMenu();if(!preserve){$("rows").replaceChildren();next=0;}}$("more").hidden=true;$("recover").replaceChildren();$("rows").setAttribute("aria-busy","true");if(!preserve)$("status").textContent=L("正在读取…","Loading…");
  try{let s=await json("conversations?"+params,{signal:catalogController.signal});if(n!==epoch)return;
    const items=[...s.items];
    // Revalidate the already loaded pages, not just page one. Swap atomically;
    // a network error leaves the current catalog usable rather than flashing empty.
    while(preserve&&s.has_more&&s.items.length&&items.length<loaded){
      params.set("offset",String(items.length));s=await json("conversations?"+params,{signal:catalogController.signal});if(n!==epoch)return;
      const seen=new Set(items.map(i=>i.id)),fresh=s.items.filter(i=>!seen.has(i.id));if(!fresh.length)break;items.push(...fresh);
    }
    await session();if(n!==epoch)return;
    const first=$("view").options[0];first.textContent=q?L("搜索结果","Search results"):!caps.catalog_details?L("对话","Conversations"):s.listing==="updated"?L("最近更新","Recently updated"):L("最近的对话","Recent conversations");
    if(preserve){
      const container=$("rows"),existing=new Map([...container.children].map(n=>[n.dataset.cid,n]));
      const updated=items.map(item=>{const old=existing.get(item.id);return old&&rowSignatures.get(old)===rowSignature(item)&&!old.querySelector(".row-notice")?old:row(item);});
      const keep=new Set(updated);for(const child of [...container.children])if(!keep.has(child))child.remove();
      let cursor=container.firstChild;for(const child of updated){if(cursor===child)cursor=cursor.nextSibling;else container.insertBefore(child,cursor);}
      next=items.length;
      const restored=[...$("rows").children].find(r=>r.dataset.cid===anchorId);scroll.scrollTop=restored?restored.offsetTop-anchorOffset:top;
      if(focusRow&&document.activeElement===document.body)focus(document.querySelector(`[data-cid="${focusRow}"] ${focusClass}`)||$("q"));
    }else{$("rows").append(...items.map(row));next+=items.length;}
    $("more").hidden=!s.has_more;
    $("status").textContent=next?"":q?L("没有匹配的对话。","No matching conversations."):view==="pinned"?L("此范围内没有置顶对话。","No pinned conversations in this scope."):L("此处还没有对话。","No conversations here yet.");
    if(!next)emptyActions(q,filter,view);
  }catch(e){if(n!==epoch||e.name==="AbortError")return;$("status").textContent=problem(e);$("recover").append(btn(L("重试","Retry"),()=>load(reset,preserve),"text-action"));}
  finally{if(n===epoch)$("rows").removeAttribute("aria-busy");}
}
let options;
async function readOptions(){if(!device||!caps.context_settings)return;
  const owner=device,v=await json("context/options",undefined,owner);await session(owner);options=v;$("ai-options").hidden=false;
  $("ai-files").checked=v.attachments==="include";$("ai-handoff").checked=v.continuation==="auto";}
$("ai-save").onclick=()=>run($("ai-save"),async()=>{if(!options)return;
  const body={preset_id:options.preset_id,revision:options.revision,include_attachments:$("ai-files").checked,include_continuation:$("ai-handoff").checked};
  try{options=await json("context/options",ReaderClient.json("PUT",body));$("ai-status").textContent=L("已保存","Saved");}
  catch(e){await readOptions();throw e;}
});
function preferencesSnapshot(){return {project:$("target").value,textOnly:$("text-only").checked,showName:$("share-label").checked,lookup:$("source-lookup").checked};}
function restorePreferences(){if(!preferences)return;$("target").value=preferences.project;$("text-only").checked=preferences.textOnly;$("share-label").checked=preferences.showName;$("source-lookup").checked=preferences.lookup;$("preferences-status").textContent="";}
async function readPreferences(){const owner=device,n=++preferencesRun;if(!owner)return;
  const {destination:d,sourceLookupDevice}=await storage.get(["destination","sourceLookupDevice"]);await session(owner);if(n!==preferencesRun)return;
  const valid=d?.device===owner.id&&[...$("target").options].some(o=>o.value===(d.project||""));
  preferences={project:valid?d.project||"":"",textOnly:valid&&!!d.textOnly,showName:valid&&!!d.showName,lookup:sourceLookupDevice===owner.id};restorePreferences();
}
// Chrome compares up to four numeric components; missing trailing components are zero.
function newerVersion(candidate,installed){
  function parts(v){
    if(typeof v!=="string"||!/^\d{1,5}(?:\.\d{1,5}){0,3}$/.test(v))return null;
    const a=v.split(".");return a.every(s=>String(Number(s))===s&&Number(s)<=65535)?a.map(Number):null;
  }
  const a=parts(candidate),b=parts(installed);if(!a||!b)return false;
  for(let i=0;i<4;i++)if((a[i]||0)!==(b[i]||0))return (a[i]||0)>(b[i]||0);
  return false;
}
let distributionRead=0;
function hideDistribution(){
  const link=$("distribution-update");link.hidden=true;link.removeAttribute("href");link.textContent="";
  return ++distributionRead;
}
async function checkDistribution(){
  const n=hideDistribution(),owner=device;if(owner?.origin!==READER_ORIGIN)return;
  try{
    const info=await json("distribution",undefined,owner);
    if(n!==distributionRead||!$("settings").open||!surfaceActive||typeof info?.stale!=="boolean"||
      !newerVersion(info.version,chrome.runtime.getManifest().version))return;
    const link=$("distribution-update");
    link.textContent=L("查看插件更新 "+info.version,"View extension update "+info.version);
    link.href=READER_ORIGIN+"/extension/devices#install";link.hidden=false;
  }catch{/* Optional on older or offline Readers. Never block settings or start an install. */}
}
function settings(b){
  if($("history").open)$("history").close();
  settingsOwner=b;restorePreferences();void readPreferences().catch(showError);
  $("mapping-editor").hidden=true;$("mapping-settings").setAttribute("aria-expanded","false");
  if(!$("settings").open){$("settings").showModal();void checkDistribution();}
  focus(!device?$("auth-action"):!$("dest").hidden&&!$("target").disabled?$("target"):$("settings").querySelector(".dismiss"));
  readOptions().catch(showError);
}
$("settings-label").onclick=()=>settings($("settings-label"));$("destination-needed").onclick=()=>settings($("destination-needed"));
function restoreDialogOwner(dialog,opener){
  // Native close may already have restored the opener. A queued `close` must
  // not move focus back from the user's next control, including another dialog.
  if(!dialog.open&&(document.activeElement===document.body||dialog.contains(document.activeElement)))focus(opener);
}
$("settings").onclose=()=>{if(!$("settings").open){hideDistribution();closeSiteEditor();}restoreDialogOwner($("settings"),settingsOwner?.hidden?$("settings-label"):settingsOwner);if(refreshNeeded)queueRefresh();};
const observeTasks=()=>chrome.runtime.sendMessage({kind:"observe-tasks",origin:READER_ORIGIN}).catch(()=>{});
function renderIdentity(){
  // Display names (even email-shaped ones) are not verified email addresses.
  const email=typeof device?.email==="string"?device.email.trim():"";
  $("identity").textContent=device?(email||L("已连接","Connected")):L("未连接","Not connected");
}
$("history-link").onclick=async()=>{
  if(!device||!surfaceActive||$("history").open||$("settings").open)return;
  // Open synchronously. A late ledger read must never reopen a closed dialog.
  const owner=device,history=$("history");
  history.querySelector(".dialog-error")?.remove();
  // Keep stale actions out of reach until the current device's ledger is ready.
  $("history-list").hidden=true;$("history-status").hidden=false;
  setText("history-status","正在读取任务…","Loading tasks…");
  closeMenu();history.showModal();
  try{await renderJobs();}catch(e){
    if(history.open&&sameOwner(owner,device)&&$("history-list").hidden)
      setText("history-status","无法读取本机任务。请关闭后重试。","Could not read local tasks. Close and reopen to retry.");
    return;
  }
  if(history.open&&sameOwner(owner,device))void observeTasks();
};
$("jobs").addEventListener("toggle",e=>{
  if(!e.target.open&&e.target.isConnected)void renderJobs().catch(showError);
},true);
$("jobs").addEventListener("focusout",e=>{
  if(!$("jobs").contains(e.relatedTarget))void renderJobs().catch(showError);
});
$("history").onclose=()=>{
  restoreDialogOwner($("history"),$("history-link"));
  if(refreshNeeded)queueRefresh();
};
async function init(retry=false){
  // A registered device can still be disconnected while its catalog is
  // unavailable. Never offer an empty project picker as a writable destination.
  const retryButton=$("boot-retry"),generation=++bootEpoch;
  try{
  await ReaderClient.trust;const stored=await storage.get("device");if(generation!==bootEpoch)return;
  device=stored.device?.origin===READER_ORIGIN?stored.device:null;const owner=device;
  $("pair").hidden=!!device;$("settings-label").hidden=false;
  renderSite();renderIdentity();$("auth-status").textContent="";
  $("auth-action").textContent=device?L("重新连接","Reconnect"):L("连接 Reader","Connect to Reader");
  $("disconnect").hidden=$("library-bar").hidden=$("mapping-settings").hidden=!device;
  $("boot").hidden=!device;$("search").hidden=$("library").hidden=$("dest").hidden=$("choose").disabled=true;if(!device){await showPair("status");return;}

  $("boot-status").textContent=L("正在读取资料…","Loading library…");
  // Local tasks remain accessible even if the catalog cannot be loaded.
  void renderJobs().catch(showError);
  const available=await json("capabilities",undefined,owner);if(generation!==bootEpoch)return;
  const scopes=await json("projects",undefined,owner);if(generation!==bootEpoch)return;
  caps=available;projects=scopes;pOptions($("filter"),true);pOptions($("target"),false);
  if(!caps.context_settings){options=null;$("ai-options").hidden=true;}
  $("view").replaceChildren(opt(caps.catalog_details?"recent":"library",caps.catalog_details?L("最近的对话","Recent conversations"):L("对话","Conversations")));
  if(caps.catalog_details)$("view").append(opt("pinned",L("已置顶","Pinned")));
  const {destination:d,sourceLookupDevice}=await storage.get(["destination","sourceLookupDevice"]);await session(owner);if(generation!==bootEpoch)return;
  const valid=d?.device===device.id&&[...$("target").options].some(o=>o.value===(d.project||""));
  $("source-lookup-setting").hidden=caps.source_lookup!==true;$("source-lookup").checked=sourceLookupDevice===device.id;
  if(valid){$("target").value=d.project||"";$("share-label").checked=!!d.showName;$("text-only").checked=!!d.textOnly;}
  else {
    $("target").value="";$("share-label").checked=$("text-only").checked=false;
    if(d?.device===owner.id)await navigator.locks.request("reader-device",async()=>{
      await session(owner);if(generation!==bootEpoch)return;
      const latest=(await storage.get("destination")).destination;
      if(generation===bootEpoch&&JSON.stringify(latest)===JSON.stringify(d))await storage.remove("destination");
    });
    if(generation!==bootEpoch)return;
  }
  $("destination-needed").hidden=valid||!caps.capture;
  $("target-label").textContent=caps.capture?L("新对话保存到","Save new conversations to"):
    L("此实例未启用网页保存。资料浏览和导出仍可用。","Web capture is unavailable. Browsing and export are still available.");
  $("target").disabled=$("text-only").disabled=$("share-label").disabled=!caps.capture;
  $("choose").disabled=!caps.capture&&!caps.source_lookup;
  preferences=preferencesSnapshot();
  const returnToSearch=retry&&(document.activeElement===retryButton||document.activeElement===document.body);
  $("dest").hidden=$("search").hidden=$("library").hidden=false;$("boot").hidden=retryButton.hidden=true;
  if(returnToSearch)focus($("q"));
  await renderJobs();if(generation!==bootEpoch)return;void observeTasks();await load(true);
  }catch(e){
    if(generation!==bootEpoch||e.name==="AbortError")return;
    $("search").hidden=$("library").hidden=$("dest").hidden=$("choose").disabled=true;
    $("boot").hidden=retryButton.hidden=false;$("boot-status").textContent=e.status===404?
      L("此 Reader 未提供插件资料接口。请核对服务器版本和实例策略。","The extension catalog is unavailable on this Reader. Check the server version and its policy."):problem(e);
    $("pair").hidden=!!device&&e.status!==401;$("settings-label").hidden=false;
    if(e.status===401){$("auth-status").textContent=L("授权已失效，请重新连接。","Authorization expired. Reconnect to continue.");$("connect").hidden=false;}
  }
}
$("boot-retry").onclick=()=>run($("boot-retry"),()=>init(true));
$("dest").onchange=()=>{preferencesRun++;$("preferences-status").textContent=L("尚未保存","Unsaved changes");};
$("dest").onsubmit=e=>{e.preventDefault();run($("choose"),async()=>{
  const owner=device,draft=preferencesSnapshot(),name=$("target").selectedOptions[0]?.text;
  await navigator.locks.request("reader-device",async()=>{await session(owner);if(!caps.capture&&!caps.source_lookup||caps.capture&&!name)throw Error("Unavailable destination");
    await storage.set({...(caps.capture?{destination:{device:owner.id,project:draft.project||null,textOnly:draft.textOnly,showName:draft.showName,name}}:{}),
      ...(caps.source_lookup?{sourceLookupDevice:draft.lookup?owner.id:null}:{})});
  });preferences=draft;$("preferences-status").textContent=L("已保存","Saved");$("destination-needed").hidden=true;announce(L("设置已保存。","Preferences saved."));});};
let pairClock;
async function showPair(action){
  clearTimeout(pairClock);let p;
  try{p=await ReaderClient.pair(action);}catch(e){if(action==="poll")pairClock=setTimeout(()=>showPair("poll").catch(showError),6000);throw e;}
  if(p?.connected){await init();return;}
  $("pair-info").hidden=!p;$("connect").hidden=!!p;$("short-code").textContent=p?.code||"";
  if(p)pairClock=setTimeout(()=>showPair("poll").catch(showError),5300);
  else if(action==="poll")$("error").textContent=L("短码已失效。请重新连接。","The code expired. Connect again.");
}
$("connect").onclick=()=>run($("connect"),()=>showPair(device?"reconnect":"start"));$("pair-cancel").onclick=()=>run($("pair-cancel"),()=>showPair("cancel"));
$("auth-action").onclick=()=>{ $("settings").close();$("pair").hidden=false;$("connect").click();};
setText("mapping-settings","管理来源项目对应关系","Manage import destinations");
setText("staging-settings","导入暂存位置","Import staging location");
$("staging-settings").onclick=()=>chrome.tabs.create({url:chrome.runtime.getURL("center.html#storage")});
async function editSavedMappings(){
  const box=$("mapping-editor"),owner=device;if(!owner)return;const {batchMappings=[]}=await storage.get("batchMappings");await session(owner);
  const own=batchMappings.filter(m=>m.user===owner.user&&m.origin===READER_ORIGIN),lines=[];
  let number=0;for(const m of own)for(const [group,value] of Object.entries(m.targets||{})){
    const line=node("div","line"),id="remembered-destination-"+(++number),name=ReaderRoutes.projectName(m.labels?.[group],group.slice(8))||
      (group==="unclassified"?L("未分类","Unclassified"):group==="unknown"?L("项目待确认","Unconfirmed project"):group==="*"?L("共同目标","Shared destination"):L(`来源项目 ${number}`,`Source project ${number}`));
    const label=node("label","",name),select=node("select");label.htmlFor=select.id=id;select.add(opt("",L("未分类","Unclassified")));
    for(const project of projects)if(uuid(project.id)&&!project.default)select.add(opt(project.id,ReaderRoutes.projectName(project.name,project.id)||L("未命名项目","Unnamed project")));
    if(value&&!Array.from(select.options).some(o=>o.value===value)){const o=opt("unavailable",L("原项目不可用","Previous destination unavailable"));o.disabled=true;select.add(o);select.value="unavailable";}else select.value=value||"";
    const mutate=next=>navigator.locks.request("reader-device",async()=>{
      const {batchMappings:saved=[],device:now}=await storage.get(["batchMappings","device"]);if(!now||now.id!==owner.id||now.user!==owner.user||now.origin!==READER_ORIGIN)throw Error("owner-changed");
      const target=saved.find(x=>x.origin===m.origin&&x.user===m.user&&x.source===m.source);
      if(!target||!Object.hasOwn(target.targets,group)||target.targets[group]!==value)throw Object.assign(Error("stale"),{status:409});
      if(next===undefined){delete target.targets[group];if(target.labels)delete target.labels[group];}else target.targets[group]=next||null;
      await storage.set({batchMappings:saved.filter(x=>x!==target||Object.keys(target.targets).length)});
    }).then(editSavedMappings);
    select.onchange=()=>{if(!select.value||projects.some(p=>p.id===select.value&&!p.default))void mutate(select.value).catch(showError);};
    line.append(label,select,btn(L("忘记","Forget"),()=>mutate(undefined)));lines.push(line);
  }
  box.replaceChildren(...(lines.length?lines:[node("p","",L("尚无已记住的项目。","No remembered destinations."))]));box.hidden=false;
}
$("mapping-settings").onclick=()=>run($("mapping-settings"),async()=>{const box=$("mapping-editor");if(box.hidden)await editSavedMappings();else box.hidden=true;$("mapping-settings").setAttribute("aria-expanded",String(!box.hidden));});
$("disconnect").onclick=()=>run($("disconnect"),async()=>{await ReaderClient.disconnect();location.reload();});
$("q").oncompositionstart=()=>{composing=true;clearTimeout(timer);epoch++;catalogController?.abort();};$("q").oncompositionend=()=>{composing=false;schedule();};
function schedule(){if(composing)return;clearTimeout(timer);epoch++;catalogController?.abort();timer=setTimeout(()=>load(true),180);}
$("q").oninput=schedule;$("search").onsubmit=e=>{e.preventDefault();if(!composing)load(true);};
$("filter").onchange=$("view").onchange=()=>load(true);$("more").onclick=()=>run($("more"),()=>load(false));
ReaderStore.onChanged.addListener((c,area)=>{if(area!=="local")return;if(c.device&&(c.device.newValue?.id!==device?.id||c.device.newValue?.user!==device?.user||c.device.newValue?.origin!==device?.origin)){catalogController?.abort();epoch++;projects=[];caps={};options=null;
  preferences=null;preferencesRun++;hideDistribution();device=null;resetJobs();
  $("ai-options").hidden=$("source-lookup-setting").hidden=true;$("ai-status").textContent="";$("mapping-editor").replaceChildren();void init().catch(showError);return;}
  if(c.device){device=c.device.newValue;renderIdentity();}
  if(c.jobs||c.exportJob||c.seenWarnings||c.hiddenTasks)renderJobs().catch(showError);
  const completed=jobs=>(jobs||[]).filter(j=>j.device===device?.id&&["done","append-complete"].includes(j.phase)).map(j=>[j.key,j.result]);
  if(c.jobs&&JSON.stringify(completed(c.jobs.newValue))!==JSON.stringify(completed(c.jobs.oldValue)))queueRefresh();
});
function queueRefresh(){refreshNeeded=true;clearTimeout(refreshTimer);if(!surfaceActive)return;
  refreshTimer=setTimeout(()=>{if(!surfaceActive||$("library").hidden)return;
    if(pendingRows.size||document.querySelector("dialog[open]")||$("row-menu").matches(":popover-open"))return;
    refreshNeeded=false;void load(true,true);
  },250);
}
function surfaceState(e){const detail=e.detail;if(!detail||typeof detail.active!=="boolean")return;
  const reopened=detail.active&&!surfaceActive;surfaceActive=detail.active;
  if(!surfaceActive){preferencesRun++;clearTimeout(refreshTimer);closeMenu();for(const d of document.querySelectorAll("dialog[open]"))d.close();restorePreferences();return;}
  if(reopened&&device)void renderJobs().catch(showError);
  if(reopened||refreshNeeded)queueRefresh();if(detail.settings)settings($("settings-label"));
}
addEventListener("reader-surface-state",surfaceState);
document.addEventListener("visibilitychange",()=>surfaceState({detail:{active:!document.hidden}}));
init().then(()=>{if(globalThis.ReaderFrameState)surfaceState({detail:ReaderFrameState});}).catch(showError);setInterval(pollExport,1600);
