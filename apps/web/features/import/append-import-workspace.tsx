"use client";

import Link from "next/link";
import dynamic from "next/dynamic";
import {useRouter} from "next/navigation";
import {createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode} from "react";
import {useQuery, useQueryClient} from "@tanstack/react-query";
import {ArrowLeft, Check, FileInput} from "lucide-react";
import {usePreferences} from "../../components/preferences-provider";
import {ApiRequestError, appendImportApi, getAdaptiveUploadReceipt, getConversation, getProjects, uploadWriteIssue,
  type AppendInput, type AppendReview, type AppendStatus} from "../../lib/api";
import {authenticationGeneration, AUTH_GENERATION_CHANGED_EVENT, OFFLINE_ACCESS_LOCKED_EVENT} from "../../lib/offline-access";
import {getCurrentOfflineRuntimeUserId} from "../../lib/auth-client";
import {APPEND_PAGE_SIZE, appendDraftKey, decodeAppendDraft, discardAppendDraft, type AppendDraft} from "../../lib/append-selection";
import {APPEND_RANGE_LIMIT, LEGACY_APPEND_LIMIT, appendEncodings, appendSelectedCount, appendSelectionHas, appendSelectionPayload,
  appendSelectionRanges, equalAppendRanges, mergeAppendRanges, removeAppendRange, type AppendRange} from "../../lib/append-selection";

const plain="inline-flex min-h-11 max-w-full items-center gap-2 rounded-md px-2 text-sm font-medium text-accent hover:bg-subtle focus-visible:ring-2 focus-visible:ring-[var(--focus)] disabled:opacity-50";
const primary="btn-primary inline-flex min-h-11 max-w-full items-center justify-center gap-2 [overflow-wrap:anywhere] rounded-lg px-4 py-2 text-sm font-semibold focus-visible:ring-2 focus-visible:ring-[var(--focus)] disabled:opacity-50";
const field="min-h-11 w-full rounded-lg border border-ui bg-surface px-3 text-sm text-primary";
const api=appendImportApi;
const PrepareSource=dynamic(()=>import("./append-prepare-source"));
const busyState=(s?:AppendStatus)=>!!s&&!s.result&&["uploaded","pending","analyzing","queued","processing"].includes(s.status);
const canChangeSource=(s:AppendStatus)=>!busyState(s)&&!s.result&&!s.pending_receipt&&!s.submitted_selection;
export function isAppendSourceRejected(error:unknown){
  return error instanceof ApiRequestError&&error.status>=400&&error.status<500&&![408,429].includes(error.status)
    &&!["IMPORT_UPLOAD_REQUEST_PENDING","IMPORT_UPLOAD_REQUEST_CONFLICT","IMPORT_UPLOAD_RECEIPT_UNAVAILABLE",
      "APPEND_ALREADY_SUBMITTED","APPEND_NOT_READY"].includes(error.code??"");
}
const zhRole=(role:string,zh:boolean)=>({user:zh?"提问":"User",assistant:zh?"回答":"Assistant",system:zh?"系统":"System",tool:zh?"工具":"Tool"}[role]??(zh?"消息":"Message"));
export const AppendDialogContext=createContext<{
  staged:(id:string,key:string)=>void; done:()=>void; choose:()=>void; target?:string;
  uploadKey?:string; receiving?:(key:string)=>void; rejected?:()=>void;
}|null>(null);

function failureText(s:AppendStatus,zh:boolean){
  const failure=s.failure;
  if(failure?.recovery==="free_storage")return zh?"Reader 存储空间不足。请管理员释放空间后重新核对；来源和勾选已保留。":"Reader storage is full. Ask an administrator to free space, then review again. Source and selection are kept.";
  if(s.submitted_selection?.new_project_id){
    if(failure?.recovery==="system_support")return zh?"未能新建对话。已保留勾选，请联系管理员检查。":"Could not create the conversation. Your selection is kept. Contact an administrator.";
    return zh?"上次未能新建对话。已保留勾选，请核对项目后重试。":"The conversation was not created. Check the project and retry with your saved selection.";
  }
  if(failure?.recovery==="system_support")return zh?"服务端未能安全完成此追加。来源和勾选已保留；请联系管理员检查，不要重复提交。若来源包损坏，需要重新采集而不是重试同一包。":"The server could not safely complete this append. Source and selection are kept; contact an administrator or support rather than repeatedly submitting. If the source package is damaged, rebuild it instead of retrying the same package.";
  return zh?"上次追加未完成。已保留勾选，请核对当前末尾后再次确认。":"The previous append did not complete. Your selection is kept; review the current end and confirm again.";
}

const waitingText=(zh:boolean)=>zh?"正在等待服务器可用资源，服务端会自动继续。来源和勾选已保留，请勿重复提交。":"Waiting for server resources. The server will resume automatically. Source and selection are kept; do not resubmit.";
const messageCount=(n:number)=>`${n} message${n===1?"":"s"}`;
function incompleteCreationText(missing:number,zh:boolean){
  if(!missing)return zh?"来源不完整，仍用所选内容新建对话。":"Source is incomplete. Create the conversation anyway.";
  return zh?`缺少 ${missing} 项资源，仍用所选内容新建对话。`:
    `${missing} resource${missing===1?" is":"s are"} missing. Create the conversation anyway.`;
}

function useEpoch(){
  const [epoch,refresh]=useState(authenticationGeneration);
  useEffect(()=>{
    const update=()=>refresh(authenticationGeneration());
    window.addEventListener(AUTH_GENERATION_CHANGED_EVENT,update);
    window.addEventListener(OFFLINE_ACCESS_LOCKED_EVENT,update);
    return ()=>{window.removeEventListener(AUTH_GENERATION_CHANGED_EVENT,update);window.removeEventListener(OFFLINE_ACCESS_LOCKED_EVENT,update);};
  },[]);
  return epoch;
}

function Sheet({title,back,backText,children}:{title:string;back:string;backText:string;children:ReactNode}){
  const dialog=useContext(AppendDialogContext);
  if(dialog)return <div className="min-w-0 text-sm text-primary">{children}</div>;
  return <main className="h-dvh scroll-pb-24 overflow-y-auto bg-page text-primary"><div className="mx-auto w-full max-w-2xl px-4 pb-12 pt-5 sm:px-8 sm:pt-8">
    <Link href={back} className={plain}><ArrowLeft className="h-4 w-4" aria-hidden="true"/>{backText}</Link>
    <h1 className="mb-5 mt-2 border-b border-ui pb-4 text-xl font-semibold">{title}</h1>{children}
  </div></main>;
}

export function AppendFileEntry({target}:{target:string}){
  const epoch=useEpoch();
  return <FileStage key={`${target}:${epoch}`} target={target} epoch={epoch}/>;
}

function FileStage({target,epoch}:{target:string;epoch:number}){
  const zh=usePreferences().resolvedLocale==="zh-CN", router=useRouter();
  const dialog=useContext(AppendDialogContext);
  const tr=(a:string,b:string)=>zh?a:b;
  const detail=useQuery({queryKey:["append-fixed-target",target,epoch],retry:false,queryFn:({signal})=>getConversation(target,signal)});
  const [files,setFiles]=useState<File[]>([]), [sending,setSending]=useState(false), [unconfirmed,setUnconfirmed]=useState(!!dialog?.uploadKey);
  const [error,setError]=useState(""),key=useRef(dialog?.uploadKey??""),flight=useRef<AbortController|null>(null);
  useEffect(()=>()=>{flight.current?.abort();},[]);
  const submit=async()=>{
    if(flight.current||(!files.length&&!unconfirmed)||!key.current||detail.data?.status!=="active")return;
    const ctrl=new AbortController();flight.current=ctrl;setSending(true);setError("");
    dialog?.receiving?.(key.current);
    const current=()=>!ctrl.signal.aborted&&authenticationGeneration()===epoch;
    let id:string|undefined;
    try{
      if(unconfirmed)id=(await getAdaptiveUploadReceipt(key.current,ctrl.signal)).receipt?.import_id;
      if(!current())return;
      if(!id&&!files.length){
        setError(tr("尚未找到接收回执。请重新选择原文件；重试仍使用原请求，不会重复追加。","No upload receipt yet. Select the original files again; retry uses the same request without appending twice."));
        return;
      }
      if(!id)id=(await api.stage(target,files,key.current,ctrl.signal)).id;
      if(!current())return;
      // Never let a stale receipt silently take a fixed-target flow elsewhere.
      const s=await api.status(id,ctrl.signal);
      if(!current())return;
      if(s.target!==target)throw Error("Different destination");
      if(dialog)dialog.staged(s.id,key.current);else router.replace(`/append-imports/${s.id}`);
    }catch(e){
      if(!current())return;
      // A failed receipt/status read cannot turn an earlier upload into a rejection.
      const writeIssue=!id&&files.length?uploadWriteIssue(e):undefined;
      const unknown=unconfirmed||!!id||!isAppendSourceRejected(e);
      if(!unknown)dialog?.rejected?.();
      setUnconfirmed(unknown);
      setError(writeIssue==="storage_full"?tr("服务器暂存空间不足。本页保留了所选文件，空间恢复后重试会先核对回执。","Server storage is full. Your files are still selected. Retry once space is available to check the receipt first."):
        writeIssue==="incomplete_write"?tr("服务器未能写完文件。请保留当前选择，重试会先核对回执。","The server could not finish writing the file. Keep your selection. Retry checks the receipt first."):
        unknown?tr("上传结果未确认；本页保留了文件，重试会先核对原请求。","Upload not confirmed. Your files are retained; retry checks the original request first."):
        e instanceof ApiRequestError&&e.status===429?tr("Reader 正在接收其他文件，请稍后重试。","Reader is receiving another upload. Try again shortly."):
        e instanceof ApiRequestError&&e.code==="FILE_TOO_LARGE"?tr("文件超过管理员设置的追加单文件上限。","The file exceeds the per-file append limit."):
        e instanceof ApiRequestError&&e.status===413?tr("上传请求被拒绝（HTTP 413），请管理员检查网关的请求大小限制。","Upload rejected (HTTP 413). Ask an administrator to check the gateway request size limit."):
        tr("未能受理文件。请检查导入权限和文件格式。","Files were not accepted. Check import permissions and file format."));
    }finally{if(flight.current===ctrl){flight.current=null;if(current())setSending(false);}}
  };
  return <Sheet title={tr("追加导入内容","Append imported messages")} back={`/conversations/${target}`} backText={tr("返回对话","Back to conversation")}>
    {detail.isError?<p role="alert">{tr("当前对话不可用。","This conversation is unavailable.")}</p>:!detail.data?<p role="status">{tr("读取对话…","Loading conversation…")}</p>:
    <div className="space-y-5">
      {!dialog&&<div><p className="text-xs font-semibold text-secondary">{tr("固定目标","Destination")}</p><h2 className="mt-1 break-words font-semibold">{detail.data.display_title}</h2></div>}
      {detail.data.status!=="active"?<p role="alert">{tr("此对话不能追加。","This conversation cannot receive messages.")}</p>:<>
        <label className="block space-y-2"><span className="text-sm font-medium">{tr("选择来源文件","Choose source files")}</span>
          <input type="file" multiple accept=".md,.markdown,.json,.jsonl,.zip" disabled={sending||(unconfirmed&&files.length>0)} className={`${field} py-2`} onChange={e=>{
            setFiles(Array.from(e.target.files??[]));if(!unconfirmed){key.current=crypto.randomUUID();}setError("");
          }}/></label>
        <p className="text-sm text-secondary">{tr("支持 Markdown、JSON 和 ZIP（含 .context.zip）。解析后可勾选消息；只追加正文及附件。","Markdown, JSON and ZIP (including .context.zip). Review messages before appending text and attachments.")}</p>
        {error&&<p role="alert" className="text-sm text-[var(--danger)]">{error}</p>}
        <button type="button" className={primary} disabled={sending||(!files.length&&!unconfirmed)} onClick={()=>void submit()}><FileInput aria-hidden="true" className="h-4 w-4"/>
          {sending?tr("正在核对…","Checking…"):unconfirmed?tr("核对并重试","Check and retry"):tr("解析并选择内容","Review file contents")}</button>
      </>}
    </div>}
  </Sheet>;
}

export function AppendWorkspace({id}:{id:string}){
  const epoch=useEpoch();
  const owner=getCurrentOfflineRuntimeUserId();
  return <Workspace key={`${id}:${epoch}:${owner}`} id={id} epoch={epoch} owner={owner}/>;
}

function Workspace({id,epoch,owner}:{id:string;epoch:number;owner?:string|null}){
  const zh=usePreferences().resolvedLocale==="zh-CN",tr=(a:string,b:string)=>zh?a:b;
  const dialog=useContext(AppendDialogContext);
  const meta=useQuery({queryKey:["append-source",id,epoch],queryFn:({signal})=>api.status(id,signal),retry:false,
    refetchInterval:q=>busyState(q.state.data)?1200:false});
  const [book,setBook]=useState<number|null>(null),[prepare,setPrepare]=useState(false),[selectionLocked,setSelectionLocked]=useState(false);
  const s=meta.data;
  const [initial,setInitial]=useState(()=>{
    if(!owner)return null;
    try{return sessionStorage.getItem(appendDraftKey(owner,id));}catch{return "";}
  });
  const saved=useMemo(()=>s&&!s.submitted_selection&&!s.result?decodeAppendDraft(initial,s):null,[s,initial]);
  const [unsaved,setUnsaved]=useState(false);
  const saveDraft=(draft:AppendDraft)=>{
    if(!owner||s?.submitted_selection||epoch!==authenticationGeneration()||owner!==getCurrentOfflineRuntimeUserId())return;
    const key=appendDraftKey(owner,id),raw=JSON.stringify(draft);
    setInitial(raw);
    try{
      sessionStorage.setItem(key,raw);
      setUnsaved(false);
    }catch{
      // Quota exhaustion must not resurrect an older, potentially larger selection.
      try{sessionStorage.setItem(key,"");}catch{/* Storage access blocked. */}
      setUnsaved(true);
    }
  };
  const volume=book??s?.submitted_selection?.volume??(saved&&saved!=="invalid"?saved.volume:0);
  const src=s?.sources.find(x=>x.ordinal===volume)??s?.sources[0];
  useEffect(()=>{
    if(s?.result||s?.status==="cancelled"||s?.submitted_selection)discardAppendDraft(owner??null,id);
  },[owner,id,s?.result,s?.status,s?.submitted_selection]);
  const denied=meta.isError&&meta.error instanceof ApiRequestError&&[401,403,404].includes(meta.error.status);
  const target=denied?null:s?.result?.target??s?.target;
  const failed=s?.status==="failed"&&!!s.pending_receipt;
  if(dialog?.target&&s&&(s.target!==dialog.target||s.result&&s.result.target!==dialog.target)){
    return <p role="alert">{tr("这次请求不属于当前对话，已停止追加。请到任务记录核对。","This request belongs to another conversation. Appending stopped; check Tasks.")}</p>;
  }
  return <Sheet title={s?.can_create?tr("导入所选消息","Import selected messages"):tr("追加导入内容","Append imported messages")} back={target?`/conversations/${target}`:"/"}
    backText={target?tr("返回对话","Back to conversation"):tr("返回对话列表","Back to conversations")}>
    {meta.isError&&<div role="alert">{tr("暂时无法核对此次导入。当前勾选已保留；请检查网络、Reader 账号和权限，再重试读取。","Cannot check this import right now. Your selection is kept; check the network, Reader account and permission, then retry loading.")} <button className={plain} onClick={()=>void meta.refetch()}>{tr("重试","Retry")}</button></div>}
    {meta.isError&&!s?null:s?.result?denied?null:<section aria-live="polite" className="space-y-3">
      <h2 className="flex items-center gap-2 text-lg font-semibold"><Check className="h-5 w-5 text-accent" aria-hidden="true"/>{s.result.created?tr("已新建对话","Conversation created"):tr(s.result.partial?"已追加，部分资源缺失":"核对完成",s.result.partial?"Appended with missing resources":"Finished")}</h2>
      <p>{s.result.created?tr(`已导入 ${s.result.added} 条消息${s.result.partial?"，部分资源缺失":""}。`,`${messageCount(s.result.added)} imported${s.result.partial?" with missing resources":""}.`):
        tr(`已追加 ${s.result.added} 条消息，跳过 ${s.result.skipped} 条重复消息。`,`${s.result.added} appended; ${s.result.skipped} duplicates skipped.`)}</p>
      {dialog?<button type="button" className={primary} onClick={dialog.done}>{tr("完成，返回阅读","Done · return to reading")}</button>:
      <Link className={primary} href={`/conversations/${s.result.target}`}>{s.result.created?tr("打开新对话","Open new conversation"):tr("打开目标对话","Open destination conversation")}</Link>}</section>
    :s?.edition&&src&&(s.status==="previewed"||failed||!!s.pending_receipt)?<>
      {!denied&&s.sources.length>1&&<label className="mb-4 block text-sm">{tr("来源对话","Source conversation")}<select className={field} disabled={busyState(s)||selectionLocked||meta.isError} value={src.ordinal}
        onChange={e=>{
          const next=s.sources.find(b=>b.ordinal===Number(e.target.value));
          if(!next)return;
          setBook(next.ordinal);
          saveDraft({edition:s.edition!,target:s.target,volume:next.ordinal,count:next.count,page:0,ranges:[]});
        }}>{s.sources.map(b=><option key={b.ordinal} value={b.ordinal}>{b.title} · {b.count}</option>)}</select></label>}
      <ChooseMessages key={`${s.edition}:${src.ordinal}:${src.count}:${!!s.submitted_selection}`} meta={s} epoch={epoch} volume={src.ordinal} count={src.count} sourceTitle={src.title} zh={zh}
        saved={saved} unsaved={unsaved} saveDraft={saveDraft}
        unavailable={meta.isError||meta.isFetching&&!busyState(s)} concealed={denied} onLockChange={setSelectionLocked}/>
    </>:denied?null:s?.target&&["RESOLVING","NEEDS_GROUPING","BLOCKED"].includes(s.state)?<section className="space-y-3">
      <h2 className="font-semibold">{tr(s.state==="NEEDS_GROUPING"?"先核对来源文件的分组":"先确认来源格式",s.state==="NEEDS_GROUPING"?"Check how the files are grouped":"Confirm the source format first")}</h2>
      <p className="text-sm text-secondary">{tr("尚未追加任何消息。确定怎样区分提问和回答后，还需要勾选内容并确认目标末尾。","Nothing has been appended. After reviewing how messages are recognized, choose the content and confirm the destination’s end.")}</p>
      {prepare?<PrepareSource id={id} target={s.target} epoch={epoch} zh={zh} onBack={dialog?()=>setPrepare(false):undefined}/>:<button type="button" className={primary} onClick={()=>setPrepare(true)}>{tr("核对来源格式","Review source format")}</button>}
    </section>:!s||busyState(s)?<p role="status" className="text-sm text-secondary">{s?.phase==="waiting_resources"?waitingText(zh):tr("正在解析来源，尚未追加任何消息…","Analyzing the source. Nothing has been appended yet…")}</p>:
    <div role="alert" className="space-y-2 text-sm"><p>{s.state==="NEEDS_GROUPING"?tr("文件之间的对应关系不明确。请分开提交能独立解析的一条对话。","The files could not be grouped reliably. Select one self-contained conversation."):
      s.failure?failureText(s,zh):
      tr("该来源未生成可选消息。没有更改目标对话。","No selectable messages are available. The destination was not changed.")}</p>
      {dialog?canChangeSource(s)&&!meta.isError&&!meta.isFetching&&<button type="button" className={plain} onClick={dialog.choose}>{tr("重新选择来源","Choose another source")}</button>:s.target?<Link className={plain} href={`/conversations/${s.target}/append`}>{tr("重新选择来源文件","Choose source files again")}</Link>:
        <p>{tr("请返回来源页检查或重新采集；不要重复上传同一无效包。","Return to the source to check or rebuild the capture; do not upload the same invalid package again.")}</p>}</div>}
  </Sheet>;
}

function ChooseMessages({meta,epoch,volume,count,sourceTitle,zh,saved,unsaved,saveDraft,unavailable=false,concealed=false,onLockChange}:{meta:AppendStatus;epoch:number;volume:number;count:number;sourceTitle:string;zh:boolean;
  saved?:AppendDraft|"invalid"|null;unsaved?:boolean;saveDraft?:(draft:AppendDraft)=>void;
  unavailable?:boolean;concealed?:boolean;onLockChange?:(locked:boolean)=>void}){
  const dialog=useContext(AppendDialogContext);
  const tr=(a:string,b:string)=>zh?a:b, cache=useQueryClient(),edition=meta.edition!;
  const submitted=meta.submitted_selection?.edition===edition&&meta.submitted_selection.volume===volume?meta.submitted_selection:null;
  const supportsRanges=meta.selection_capabilities?.ranges===true;
  const maxRanges=meta.selection_capabilities?.max_ranges??APPEND_RANGE_LIMIT;
  const maxIndexes=meta.selection_capabilities?.legacy_max_indexes||LEGACY_APPEND_LIMIT;
  const limits={max_ranges:maxRanges,legacy_max_indexes:maxIndexes};
  const draftProblem=unsaved?"unsaved":saved==="invalid"?"invalid":null;
  const [page,go]=useState(saved&&saved!=="invalid"?saved.page:0),[picked,setPicked]=useState<AppendRange[]>(()=>submitted?appendSelectionRanges(submitted)
    :saved?saved==="invalid"?[]:saved.ranges
    :(dialog||meta.excerpt)&&count>0&&(supportsRanges||count<=maxIndexes)?[[0,count]]:[]);
  const pickedCount=appendSelectedCount(picked);
  const canCreate=!dialog&&!meta.target&&meta.excerpt&&meta.can_create===true;
  const [create,setCreate]=useState(!!submitted?.new_project_id),[projectId,setProjectId]=useState(submitted?.new_project_id??"");
  const creating=canCreate&&create;
  const [chosen,setChosen]=useState<{id:string;title:string|null}|null>(()=>!meta.target&&submitted?.target?{id:submitted.target,title:null}:null), [q,search]=useState(""),[destPage,setDestPage]=useState(0);
  const [manualReview,setReview]=useState<AppendReview|null>(null),[dismissed,dismiss]=useState<string|null>(null),[note,setNote]=useState(""),[running,setRunning]=useState(false),[uncertain,setUncertain]=useState(false);
  const [share,setShare]=useState(false),[partial,setPartial]=useState(false),[changed,setChanged]=useState(false);
  const ctrl=useRef<AbortController|null>(null),reviewBox=useRef<HTMLElement|null>(null),selectionBox=useRef<HTMLElement|null>(null),focusedPage=useRef(0);
  const projectField=useRef<HTMLSelectElement|null>(null);
  useEffect(()=>()=>{ctrl.current?.abort();},[]);
  const target=creating?undefined:meta.target??chosen?.id;
  const projects=useQuery({queryKey:["append-projects",epoch],enabled:creating&&!unavailable,queryFn:({signal})=>getProjects({},signal),retry:false});
  const options=projects.data?.filter(p=>!p.is_archived);
  const project=creating&&!projects.isError?options?.find(p=>p.id===projectId):undefined;
  const projectName=project?.is_default?null:project?.name;
  const unfiled=tr("未归类","Unfiled");
  const fixed=useQuery({queryKey:["append-fixed-target",target,epoch],enabled:!unavailable&&!!target&&(!!meta.target||!chosen?.title),queryFn:({signal})=>getConversation(target!,signal),retry:false});
  const choices=useQuery({queryKey:["append-choices",meta.id,epoch,edition,volume,page],enabled:!unavailable,queryFn:({signal})=>api.choices(meta.id,edition,volume,page,signal),retry:false});
  const pageSize=choices.data?.page_size??APPEND_PAGE_SIZE;
  // The edition/volume/page query must yield the actual page before a default
  // whole-source selection can authorize a review or confirmation.
  const pageLoaded=!!choices.data&&!choices.isError&&!choices.isPlaceholderData
    &&pageSize>0&&choices.data.items.length>0&&choices.data.items.length===Math.min(pageSize,count-page*pageSize)
    &&choices.data.items.every((row,i)=>row.index===page*pageSize+i);
  const pageReady=pageLoaded&&!choices.isFetching;
  const targets=useQuery({queryKey:["append-targets",meta.id,epoch,q,destPage],enabled:!unavailable&&!creating&&!meta.target&&!chosen,
    queryFn:({signal})=>api.targets(meta.id,q,destPage,signal),retry:false});
  const waiting=busyState(meta),locked=waiting||running||uncertain||unavailable;
  const needsSupport=meta.status==="failed"&&meta.failure?.recovery==="system_support";
  const recover=meta.status==="failed"&&(!meta.failure||meta.failure.recovery==="review_in_reader")&&!unavailable
    &&meta.pending_receipt&&meta.pending_receipt!==dismissed&&submitted
    &&(creating?project&&project.id===submitted.new_project_id:target&&target===submitted.target)
    &&equalAppendRanges(picked,appendSelectionRanges(submitted))?meta.pending_receipt:null;
  // This is a read-only review. A stale queued decision never replays the
  // confirmation, grant or consent flags, even across multiple refreshes.
  const recovery=useQuery({queryKey:["append-recovery",meta.id,epoch,edition,volume,recover],enabled:!!recover&&!manualReview&&!uncertain&&pageReady,
    queryFn:({signal})=>api.review(meta.id,submitted!,signal),retry:false,refetchOnMount:"always",refetchOnWindowFocus:false});
  const candidate=manualReview??(recover&&!recovery.isFetching&&!recovery.isError?recovery.data:null);
  const matches=(r:AppendReview)=>creating?!!project&&r.new_project_id===project.id&&r.add===pickedCount&&r.skip===0:!r.new_project_id;
  const review=candidate&&matches(candidate)?candidate:null;
  const canSubmit=pageReady&&!locked&&!needsSupport&&!recovery.isFetching&&!!(target||project)&&pickedCount>0;
  // A background read can invalidate the preview while the review is in flight.
  const canAutoConfirm=useRef(pageReady&&!unavailable&&!waiting&&!needsSupport);
  useEffect(()=>{canAutoConfirm.current=pageReady&&!unavailable&&!waiting&&!needsSupport;},[pageReady,unavailable,waiting,needsSupport]);
  useEffect(()=>{onLockChange?.(locked);return()=>onLockChange?.(false);},[locked,onLockChange]);
  useEffect(()=>{if(manualReview&&!waiting&&!needsSupport)reviewBox.current?.focus();},[manualReview,waiting,needsSupport]);
  useEffect(()=>{if(creating&&note&&!projectId&&!locked)projectField.current?.focus();},[creating,note,projectId,locked]);
  useEffect(()=>{
    if(page!==focusedPage.current&&pageReady){
      focusedPage.current=page;selectionBox.current?.focus();
    }
  },[page,pageReady]);
  const clearReview=()=>{setShare(false);setPartial(false);setChanged(false);setReview(null);dismiss(meta.pending_receipt);setNote("");};
  const save=(ranges:AppendRange[],nextPage:number)=>saveDraft?.({
    edition,target:meta.target,volume,count,page:pageSize===APPEND_PAGE_SIZE?nextPage:0,ranges,
  });
  const changePage=(next:number)=>{save(picked,next);go(next);};
  const selected=(values:AppendRange[])=>{
    if(locked||!pageLoaded)return;
    const next=mergeAppendRanges(values);
    const {canRange,canIndex}=appendEncodings(next,supportsRanges,limits);
    if(next.length&&!supportsRanges&&!canIndex){
      setNote(tr(`此 Reader 当前允许单次选择 ${maxIndexes} 条；当前勾选未变。`,`This Reader currently allows ${maxIndexes} messages per selection. Your selection is unchanged.`));return;
    }
    if(next.length&&!canRange&&!canIndex){
      setNote(tr(`选择过于零散，最多支持 ${maxRanges} 个连续区间。请合并相邻选择；当前勾选未变。`,
        `Selection is too fragmented: up to ${maxRanges} continuous ranges are supported. Select adjoining messages; your selection is unchanged.`));return;
    }
    clearReview();save(next,page);setPicked(next);
  };
  const acceptReview=(r:AppendReview)=>{clearReview();setReview(r);};
  const taskKey=["append-source",meta.id,epoch];
  const run=async(action:"review"|"confirm"|"check")=>{
    if(ctrl.current||waiting||unavailable||(action!=="check"&&!canSubmit))return;
    const ac=new AbortController();ctrl.current=ac;setRunning(true);setNote("");
    const current=()=>!ac.signal.aborted&&authenticationGeneration()===epoch;
    try{
      if(action==="check"){
        const now=await api.status(meta.id,ac.signal); if(!current())return;cache.setQueryData(taskKey,now);setUncertain(false);
        if(!busyState(now)&&!now.result){clearReview();setNote(creating?tr("尚未新建对话，请重新核对项目。","No conversation created. Check the project again."):tr("尚未确认成功，请重新核对末尾。","No confirmed result. Review the end again."));}
      }else{
        const destination=project?{new_project_id:project.id}:{target:target!};
        const data:AppendInput={...destination,edition,volume,...appendSelectionPayload(picked,supportsRanges,limits)};
        if(action==="review"){
          const r=await api.review(meta.id,data,ac.signal);
          if(!current())return;
          if(!matches(r))throw Error("Unexpected selection or destination");
          if(canAutoConfirm.current&&(dialog||creating&&r.project_name===projectName)&&r.add>0&&!r.live_share&&!r.partial&&!r.changed){
            // This click authorizes only the exact freshly reviewed selection.
            // A moved tail still returns to review; never silently reconfirm it.
            action="confirm";
            const now=await api.confirm(meta.id,data,r.receipt,{allow_share:false,allow_partial:false,allow_changed:false},ac.signal);
            if(current()){cache.setQueryData(taskKey,now);clearReview();}
          }else acceptReview(r);
        }else if(review){
          const now=await api.confirm(meta.id,data,review.receipt,{allow_share:share,allow_partial:partial,allow_changed:changed},ac.signal);
          if(current()){cache.setQueryData(taskKey,now);clearReview();}
        }
      }
    }catch(e){
      if(!current())return;
      if(e instanceof ApiRequestError&&e.code==="APPEND_REVIEW_CHANGED"&&e.details?.review&&matches(e.details.review as AppendReview)){
        acceptReview(e.details.review as AppendReview);
        if(creating)void projects.refetch();
        setNote(creating?tr("项目或所选内容已变化，请核对后确认。","The project or selection changed. Review before creating."):tr("末尾或分享状态已变化。已保留勾选，请核对新的末尾后再次确认。","The end or sharing changed. Your selection is kept; review the new end and confirm again."));
      }else if(creating&&e instanceof ApiRequestError&&e.code==="APPEND_PROJECT_UNAVAILABLE"){
        clearReview();setProjectId("");void projects.refetch();
        setNote(tr("原项目已不可用，请重新选择项目。已保留勾选。","Project unavailable. Choose another project. Your selection is kept."));
      }else if(action!=="check"&&e instanceof ApiRequestError&&e.status<500&&e.status!==408
        &&!["APPEND_ALREADY_SUBMITTED","APPEND_NOT_READY"].includes(e.code??"")){
        clearReview();setUncertain(false);
        setNote(e.code==="APPEND_TARGET_READ_ONLY"?tr("目标已归档或只读。勾选已保留；请恢复目标的可写状态，或更改目标后重新核对。","The destination is archived or read-only. Your selection is kept; restore write access or change destination and review again."):
          e.code==="APPEND_SOURCE_CHANGED"?tr("暂存来源已改变或不可用。勾选已保留，请检查来源或重新采集；不要重复提交旧包。","The staged source changed or is unavailable. Your selection is kept; check or rebuild the source, not the old package."):
          [401,403,404].includes(e.status)?tr("请检查 Reader 登录、目标和插件授权。勾选已保留，恢复权限后重新核对。","Check Reader sign-in, destination and extension permission. Your selection is kept; restore access and review again."):
          tr("这次请求未受理。勾选已保留；请检查选择编码、服务器能力或稍后重新核对。","This request was not accepted. Your selection is kept; check the selection and server capability, or review again later."));
      }else if(action==="confirm"||action==="check"||e instanceof ApiRequestError&&["APPEND_ALREADY_SUBMITTED","APPEND_NOT_READY"].includes(e.code??"")){setUncertain(true);setNote(tr(creating?"尚未确认新建结果。请先核对这次请求，不要再次发送。":"尚未确认追加结果。请先核对这次请求，不要再次发送。","The result is unconfirmed. Check this request before sending again."));}
      else {clearReview();setNote(tr("未能核对来源或目标，请检查访问权限并重试。","Could not review the source or destination. Check access and retry."));}
    }finally{if(ctrl.current===ac){ctrl.current=null;if(current())setRunning(false);}}
  };
  // Retain the same component state for a recoverable permission loss, but do
  // not leave cached private content in the DOM. Account changes still remount.
  if(concealed)return null;
  return <div className="space-y-6">
    {(!dialog||!meta.target)&&<section aria-label={tr("导入目标","Import destination")} className="border-b border-ui pb-4">
      {canCreate?<div role="group" aria-label={tr("导入方式","Import as")} className="mb-3 grid grid-cols-2 gap-1 rounded-lg bg-subtle p-1">
        {[false,true].map(value=><button key={String(value)} type="button" disabled={locked} aria-pressed={creating===value}
          className={`min-h-11 rounded-md px-2 text-sm focus-visible:ring-2 focus-visible:ring-[var(--focus)] ${creating===value?"bg-surface font-semibold text-[var(--link)] shadow-sm":"font-medium text-secondary"}`}
          onClick={()=>{if(value!==creating){clearReview();setCreate(value);}}}>
          {value?tr("新建对话","New conversation"):tr("追加到已有对话","Append to existing")}
        </button>)}
      </div>:<p className="text-xs font-semibold text-secondary">{meta.target?tr("固定目标","Destination"):tr("追加到","Append to")}</p>}
      {creating?<>{projects.isError||options?.length===0?<div role="alert" className="text-sm">{tr("无法读取项目。","Could not load projects.")} <button className={plain} onClick={()=>void projects.refetch()}>{tr("重试","Retry")}</button></div>
        :!options?<p role="status">{tr("读取项目…","Loading projects…")}</p>:<>
          <label className="block min-w-0 space-y-1 text-sm"><span>{tr("所属项目","Project")}</span>
            <select ref={projectField} className={`${field} min-w-0 max-w-full truncate`} disabled={locked} value={project?.id??""}
              onChange={e=>{clearReview();setProjectId(e.target.value);}}>
              <option value="" disabled>{tr("选择项目","Choose a project")}</option>
              {options.map(p=><option key={p.id} value={p.id}>{p.is_default?unfiled:p.name}</option>)}
            </select></label>
          {projectId&&!project&&<p role="alert" className="mt-2 text-sm">{tr("原项目已不可用，请重新选择。","Project unavailable. Choose another project.")}</p>}
          {!projectId&&note&&<p role="alert" className="mt-2 text-sm text-secondary">{note}</p>}
        </>}</>:meta.target||chosen?<div className="mt-1 flex items-center justify-between gap-3"><h2 className="min-w-0 flex-1 font-semibold [overflow-wrap:anywhere]">{fixed.data?.display_title??chosen?.title??(fixed.isError?tr("目标对话暂不可用","Destination unavailable"):tr("正在核对目标对话…","Checking destination…"))}</h2>
        {!meta.target&&<button type="button" className={`${plain} shrink-0 whitespace-nowrap`} disabled={locked} onClick={()=>{clearReview();setChosen(null);}}>{tr("更改对话","Change conversation")}</button>}</div>:
      <><label className="my-2 block text-sm">{tr("查找目标对话","Find destination by title")}<input className={field} type="search" maxLength={200} value={q} onChange={e=>{search(e.target.value);setDestPage(0);}}/></label>
        {targets.isError?<button className={plain} onClick={()=>void targets.refetch()}>{tr("重试读取目标","Retry loading destinations")}</button>:targets.isLoading?<p role="status">{tr("查找中…","Searching…")}</p>:
        <ul className="max-h-56 divide-y overflow-y-auto">{targets.data?.items.map(x=><li key={x.id}><button type="button" disabled={locked} className={`${plain} w-full justify-between text-start`} onClick={()=>{clearReview();setChosen(x);}}><span className="min-w-0 [overflow-wrap:anywhere]">{x.title}</span><span className="min-w-0 text-xs text-secondary [overflow-wrap:anywhere]">{x.project??tr("未归类","Unfiled")}</span></button></li>)}</ul>}
        {targets.data&&!targets.data.items.length&&<p>{tr("没有匹配的活动对话。","No matching active conversations.")}</p>}
        {(destPage>0||targets.data?.more)&&<div><button className={plain} disabled={!destPage} onClick={()=>setDestPage(destPage-1)}>{tr("上一页目标","Previous targets")}</button><button className={plain} disabled={!targets.data?.more} onClick={()=>setDestPage(destPage+1)}>{tr("下一页目标","More targets")}</button></div>}
      </>}</section>}
    <section ref={selectionBox} tabIndex={-1} aria-label={tr("来源消息选择","Source message selection")} className="min-w-0 space-y-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--focus)]">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0"><h2 className="[overflow-wrap:anywhere] font-semibold">{sourceTitle}</h2>
          <p role="status" aria-atomic="true" className="mt-1 text-sm text-secondary">{tr(`共 ${count} 条消息 · 已选 ${pickedCount} 条`,`${messageCount(count)} · ${pickedCount} selected`)}</p></div>
        {dialog&&meta.status==="previewed"&&canChangeSource(meta)&&!uncertain&&<button type="button" className={`${plain} shrink-0`} disabled={locked} onClick={dialog.choose}>{tr("重新选择来源","Choose another source")}</button>}
      </div>
      {draftProblem&&<p role="status" className="text-sm text-secondary">{draftProblem==="invalid"
        ?tr("无法核对上次的勾选，请重新选择消息。","The previous selection could not be verified. Select messages again.")
        :tr("本页保留了勾选，刷新后可能丢失。","Your selection is available on this page but may be lost on refresh.")}</p>}
      {!supportsRanges&&count>maxIndexes&&<p className="text-sm text-secondary">{tr(`此 Reader 一次最多选择 ${maxIndexes} 条；升级后可使用范围选择，不会自动拆成多次追加。`,`This Reader supports up to ${maxIndexes} messages per selection. Upgrade to use ranges; no automatic batch appends.`)}</p>}
      {pageLoaded&&<div role="group" aria-label={tr("消息选择操作","Message selection actions")} className="flex min-h-11 flex-wrap items-center justify-end gap-2">
        {(supportsRanges||count<=maxIndexes)&&<button type="button" className={plain} disabled={locked||!count||pickedCount===count}
          onClick={()=>selected([[0,count]])}>{tr(`全选 ${count} 条`,`Select all ${count}`)}</button>}
        {count>pageSize&&<button type="button" className="inline-flex min-h-11 items-center rounded-lg border border-ui bg-surface px-3 text-sm font-medium text-accent hover:bg-subtle focus-visible:ring-2 focus-visible:ring-[var(--focus)] disabled:opacity-50"
          disabled={locked||!choices.data?.items.length} onClick={()=>selected([...picked,...(choices.data?.items??[]).map((r):AppendRange=>[r.index,r.index+1])])}>{tr("全选本页","Select this page")}</button>}
        {pickedCount>0&&<button type="button" className={plain+" text-secondary"} disabled={locked} onClick={()=>selected([])}>{tr("清空","Clear")}</button>}
      </div>}
      {!pageLoaded&&(choices.isFetching||choices.isLoading)?<p role="status">{tr("读取消息…","Loading messages…")}</p>:
        !count?<p role="status">{tr("没有可选消息。","No messages to select.")}</p>:
        !pageLoaded?<div role="alert" className="text-sm">{tr("未能读取本页消息。","Could not load this page of messages.")} <button type="button" className={plain} disabled={unavailable} onClick={()=>void choices.refetch()}>{tr("重试读取消息","Retry loading messages")}</button></div>:
        <ul className="mt-2 divide-y divide-[var(--border)] border-y border-ui">{choices.data?.items.map(r=><li key={r.index}><label className="flex min-h-11 cursor-pointer items-start gap-3 py-2 text-sm">
          <input type="checkbox" className="mt-1 shrink-0 accent-[var(--accent)]" aria-label={`${r.index+1} · ${zhRole(r.role,zh)}`} disabled={locked} checked={appendSelectionHas(picked,r.index)}
            onChange={e=>selected(e.target.checked?[...picked,[r.index,r.index+1]]:removeAppendRange(picked,r.index,r.index+1))}/>
          <span className="min-w-0"><span className="block font-medium tabular-nums">{r.index+1} · {zhRole(r.role,zh)}{r.assets>0&&<span className="ml-2 text-xs text-secondary">{tr(`${r.assets} 个附件`,`${r.assets} attachments`)}</span>}</span>
            <span className="block [overflow-wrap:anywhere] text-secondary">{r.text||tr("无文字","No text")}</span></span></label></li>)}</ul>}
      {count>pageSize&&<nav aria-label={tr("来源消息分页","Source message pages")} className="flex flex-wrap items-center gap-3"><button className={plain} disabled={locked||!page} onClick={()=>changePage(page-1)}>{tr("上一页","Previous")}</button><span aria-live="polite" className="text-xs tabular-nums">{page+1} / {Math.ceil(count/pageSize)}</span><button className={plain} disabled={locked||!pageReady||(page+1)*pageSize>=count} onClick={()=>changePage(page+1)}>{tr("下一页","Next")}</button></nav>}
    </section>
    {meta.status==="failed"&&meta.pending_receipt&&!note&&<p role="alert" className="text-sm text-secondary">{failureText(meta,zh)}</p>}
    {note&&(!creating||projectId)&&<p role="alert" className="text-sm text-secondary">{note}</p>}
    {uncertain?<button className={plain} disabled={running||unavailable} onClick={()=>void run("check")}>{tr("核对本次请求","Check this request")}</button>:
      waiting?<p role="status">{meta.phase==="waiting_resources"?waitingText(zh):submitted?.new_project_id?tr("正在新建对话，稍后可返回本页查看结果。","Creating the conversation. Return here for the result."):tr("已受理，正在核对并追加。可离开后返回本页查看结果。","Accepted. Checking and appending; return here for the result.")}</p>:
      needsSupport?null:!review?<div className={`sticky border-t border-ui bg-raised py-3 text-right ${dialog?"-bottom-5 -mx-5 px-5":"bottom-0"}`}><button type="button" className={primary} disabled={!canSubmit} onClick={()=>void run("review")}>{running?tr("正在核对…","Checking…"):creating?tr(`新建对话（${pickedCount} 条消息）`,`Create conversation (${messageCount(pickedCount)})`):dialog?tr(`追加 ${pickedCount} 条消息`,`Append ${pickedCount} messages`):tr("核对追加位置","Review append position")}</button></div>:
      <section ref={reviewBox} tabIndex={-1} className="space-y-3 border-t border-ui pt-4 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--focus)]" aria-label={creating?tr("核对新对话","Review new conversation"):tr("核对追加位置","Review append position")}>
        {creating?<h2 className="[overflow-wrap:anywhere] font-semibold">{tr(`在「${review.project_name??unfiled}」中新建《${review.title}》`,`Create “${review.title}” in “${review.project_name??unfiled}”`)}</h2>:<>
          <h2 className="[overflow-wrap:anywhere] font-semibold">{tr(`《${review.title}》的当前末尾`,`Current end of “${review.title}”`)}</h2>
          <blockquote className="[overflow-wrap:anywhere] border-l-2 border-[var(--accent)] pl-3 text-sm text-secondary">{review.tail?`${zhRole(review.tail.role,zh)} · ${review.tail.text||tr("无文字","No text")}`:tr("当前为空对话。","This conversation is empty.")}</blockquote>
        </>}
        {review.skip>0&&<p className="text-sm">{tr(`将跳过 ${review.skip} 条已存在的消息。`,`${review.skip} already present; they will be skipped.`)}</p>}
        {review.add>0&&([[review.live_share,share,setShare,tr("我了解这些新增消息会出现在实时分享中。","I understand live shares may show the new messages.")],
          [review.partial,partial,setPartial,creating?incompleteCreationText(review.missing,zh):tr(`来源不完整（已知缺少 ${review.missing} 项资源），仍追加所选正文。`,`Source is incomplete (${review.missing} known missing resources); append selected text anyway.`)],
          [review.changed>0,changed,setChanged,tr("来源内容已改变；仅在末尾追加新版本，保留旧内容。","Source content changed; append the new version at the end and keep the existing content.")]] satisfies [boolean,boolean,(v:boolean)=>void,string][]).map(([needed,value,set,label],i)=>needed?<label key={i} className="flex min-h-11 items-center gap-3 text-sm"><input type="checkbox" checked={value} disabled={locked} onChange={e=>set(e.target.checked)}/>{label}</label>:null)}
        {review.add>0?<button className={primary} disabled={!canSubmit||review.live_share&&!share||review.partial&&!partial||review.changed>0&&!changed} onClick={()=>void run("confirm")}>{creating?tr(`确认新建对话（${review.add} 条消息）`,`Confirm creation (${messageCount(review.add)})`):dialog?tr(`确认追加 ${review.add} 条消息`,`Append ${review.add} messages`):tr(`追加 ${review.add} 条消息到《${review.title}》末尾`,`Append ${review.add} messages to the end of “${review.title}”`)}</button>:dialog?<button className={plain} onClick={dialog.done}>{tr("无须追加，返回阅读","Nothing to append · return to reading")}</button>:
        <Link className={plain} href={`/conversations/${target}`}>{tr("无须追加，打开已有对话","Nothing to append. Open conversation")}</Link>}
      </section>}
  </div>;
}
