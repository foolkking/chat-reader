"use client";

import {useCallback, useEffect, useRef, useState} from "react";
import {createPortal} from "react-dom";
import {useQuery, useQueryClient} from "@tanstack/react-query";
import {FileInput, MessageSquareText, Search, X} from "lucide-react";
import {usePreferences} from "../../components/preferences-provider";
import {useDialogFocus} from "../../components/use-dialog-focus";
import {getCurrentOfflineRuntimeUserId} from "../../lib/auth-client";
import {authenticationGeneration, AUTH_GENERATION_CHANGED_EVENT, OFFLINE_ACCESS_LOCKED_EVENT} from "../../lib/offline-access";
import {appendImportApi, getAdaptiveUploadReceipt, getConversations, getTask,
  readConversationExportRequest, submitConversationExport} from "../../lib/api";
import {AppendDialogContext, AppendFileEntry, AppendWorkspace} from "./append-import-workspace";

const action="btn-secondary inline-flex min-h-11 items-center justify-center gap-2 rounded-lg px-3 text-sm disabled:opacity-50";
const primary="btn-primary inline-flex min-h-11 items-center justify-center gap-2 rounded-lg px-4 text-sm disabled:opacity-50";
const uuid=/^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i;
type Pending={key:string;source:string;job?:string;importId?:string;kind?:"file"};

/** One source-to-tail surface. Closing is not cancellation or new consent. */
export function AppendImportDialog({open,target,title,onClose}:{open:boolean;target:string;title:string;onClose:()=>void}){
  const [epoch,setEpoch]=useState(authenticationGeneration);
  useEffect(()=>{
    const reset=()=>{setEpoch(authenticationGeneration());onClose();};
    window.addEventListener(AUTH_GENERATION_CHANGED_EVENT,reset);
    window.addEventListener(OFFLINE_ACCESS_LOCKED_EVENT,reset);
    return()=>{window.removeEventListener(AUTH_GENERATION_CHANGED_EVENT,reset);window.removeEventListener(OFFLINE_ACCESS_LOCKED_EVENT,reset);};
  },[onClose]);
  return <DialogContent key={`${target}:${epoch}`} {...{open,target,title,onClose,epoch}}/>;
}

function DialogContent({open,target,title,onClose,epoch}:{open:boolean;target:string;title:string;onClose:()=>void;epoch:number}){
  const zh=usePreferences().resolvedLocale==="zh-CN",tr=(a:string,b:string)=>zh?a:b;
  const owner=getCurrentOfflineRuntimeUserId(),cache=useQueryClient();
  const root=useRef<HTMLDivElement>(null),heading=useRef<HTMLHeadingElement>(null),flight=useRef<AbortController|null>(null);
  const [mode,setMode]=useState<"conversation"|"file">("conversation"),[query,setQuery]=useState(""),[page,setPage]=useState(0);
  const [selected,select]=useState<string|null>(null),[pending,setPending]=useState<Pending|null>(null);
  const [ready,setReady]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState(""),[storageError,setStorageError]=useState(false);
  const store=`chat-reader:append-dialog:${owner??"local"}:${target}`;
  const live=()=>epoch===authenticationGeneration()&&owner===getCurrentOfflineRuntimeUserId();
  const remember=useCallback((value:Pending|null)=>{
    setPending(value);
    try{if(value)sessionStorage.setItem(store,JSON.stringify(value));else sessionStorage.removeItem(store);setStorageError(false);}
    catch{setStorageError(true);}
  },[store]);
  useEffect(()=>{
    try{
      const raw=sessionStorage.getItem(store);
      if(raw){
        const value=JSON.parse(raw) as Pending;
        if(!uuid.test(value.key)||!uuid.test(value.source)||value.job&&!uuid.test(value.job)||value.importId&&!uuid.test(value.importId)||value.kind&&value.kind!=="file")throw Error();
        setPending(value);select(value.source);
        if(value.kind==="file")setMode("file");
      }
    }catch{setStorageError(true);setError(tr("无法读取上次请求，请先到任务记录核对。","Cannot read the previous request. Check Tasks before starting again."));}
    setReady(true);
    return()=>flight.current?.abort();
  // Scope changes remount this component through the authenticated epoch.
  },[store]);
  useDialogFocus({open,rootRef:root,initialFocusRef:heading,onClose});
  const list=useQuery({queryKey:["append-source-conversations",epoch,query,page],
    enabled:open&&ready&&!pending&&mode==="conversation",retry:false,
    queryFn:({signal})=>getConversations({q:query,statusScope:"active",sort:"updated",direction:"desc",limit:20,offset:page*20},signal)});
  const job=useQuery({queryKey:["append-source-export",pending?.job,epoch],enabled:!!pending?.job&&!pending.importId,
    queryFn:({signal})=>getTask(pending!.job!,signal),retry:false,
    refetchInterval:q=>q.state.data&&["queued","processing","cancelling"].includes(q.state.data.status)?1200:false});
  const staged=useCallback((id:string)=>{
    if(epoch!==authenticationGeneration())return;
    remember({key:pending?.key??crypto.randomUUID(),source:pending?.source??target,importId:id});
  },[epoch,pending,remember,target]);
  const finish=()=>{
    remember(null);
    // Let the Reader's existing revision/window owner reconcile new messages.
    for(const prefix of ["conversation","conversation-index","reader-turn-window","toc","conversations"])
      void cache.invalidateQueries({queryKey:[prefix]});
    onClose();
  };
  const choose=()=>{remember(null);setError("");select(null);setPage(0);};
  const prepare=async()=>{
    if(flight.current||!live()||(!pending&&!selected))return;
    const ac=new AbortController();flight.current=ac;setBusy(true);setError("");
    const request=pending??{key:crypto.randomUUID(),source:selected!};
    remember(request);
    try{
      const receipt=await getAdaptiveUploadReceipt(request.key,ac.signal);
      if(!live()||ac.signal.aborted)return;
      if(receipt.receipt?.import_id){staged(receipt.receipt.import_id);return;}
      let task=request.job?await getTask(request.job,ac.signal):(await readConversationExportRequest(request.source,`append-source:${request.key}`)).task;
      if(!live()||ac.signal.aborted)return;
      if(!task)task=await submitConversationExport(request.source,{
        format:"context_package",context_scope:"full_conversation",context_attachment_policy:"include",continuation_policy:"raw_only",
      },`append-source:${request.key}`);
      if(!live()||ac.signal.aborted)return;
      remember({...request,job:task.job_id});cache.setQueryData(["append-source-export",task.job_id,epoch],task);
    }catch{if(live()&&!ac.signal.aborted)setError(tr("暂未确认准备结果。重试只核对原请求，不会重复追加。","Preparation is unconfirmed. Retry checks the original request; it never appends twice."));}
    finally{if(flight.current===ac){flight.current=null;if(live()){setBusy(false);}}}
  };
  const artifact=job.data?.status==="committed"?job.data.result.artifact_id:null;
  useEffect(()=>{
    if(!artifact||!pending||pending.importId||flight.current||busy||error||!live())return;
    const ac=new AbortController();flight.current=ac;setBusy(true);
    void appendImportApi.fromConversation(target,pending.source,artifact,pending.key,ac.signal).then(result=>{
      if(!ac.signal.aborted&&live())staged(result.id);
    }).catch(()=>{if(!ac.signal.aborted&&live())setError(tr("未能准备来源。保留了原请求，可重试核对。","Could not prepare this source. The original request is kept for retry."));})
      .finally(()=>{if(flight.current===ac){flight.current=null;if(live())setBusy(false);}});
  // This runs only for the explicit, saved Prepare request; it cannot append.
  },[artifact,pending,epoch,error,busy]);
  if(typeof document==="undefined")return null;
  const terminal=job.data&&["failed","cancelled"].includes(job.data.status);
  const controls={staged,done:finish,choose,target,uploadKey:pending?.kind==="file"?pending.key:undefined,
    receiving:(key:string)=>remember({key,source:target,kind:"file"})};
  return createPortal(<div ref={root} hidden={!open} tabIndex={-1} role="dialog" aria-modal="true" aria-labelledby="append-dialog-title"
    className={`${open?"flex":"hidden"} fixed inset-0 z-[270] items-end justify-center bg-[var(--overlay)] outline-none sm:items-center sm:p-5`}>
    <button type="button" data-dialog-backdrop aria-label={tr("关闭追加弹窗","Close append dialog")} className="absolute inset-0" onClick={onClose}/>
    <section className="relative flex max-h-[90dvh] w-full min-w-0 flex-col overflow-hidden rounded-t-2xl border border-ui bg-raised shadow-2xl sm:max-h-[min(88dvh,48rem)] sm:max-w-2xl sm:rounded-xl">
      <header className="flex shrink-0 items-start gap-3 border-b border-ui px-5 py-4">
        <div className="min-w-0 flex-1"><h2 ref={heading} tabIndex={-1} id="append-dialog-title" className="text-lg font-semibold text-primary outline-none">{tr("追加内容","Append content")}</h2>
          <p className="mt-1 text-sm text-secondary">{tr("追加到末尾：","Append to the end of: ")}<span className="break-words font-medium text-primary">{title}</span></p></div>
        <button className={action+" w-11 shrink-0 px-0"} onClick={onClose} aria-label={tr("关闭追加弹窗","Close append dialog")}><X className="h-4 w-4" aria-hidden="true"/></button>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain p-5">
        {storageError&&<p className="mb-3 text-sm text-secondary" role="status">{tr("浏览器无法可靠保存进度，请在刷新页面前核对任务。","This browser cannot reliably save progress. Check Tasks before reloading.")}</p>}
        {!ready?<p role="status">{tr("读取上次进度…","Loading saved progress…")}</p>:pending?.importId?
          <AppendDialogContext.Provider value={controls}><AppendWorkspace id={pending.importId}/></AppendDialogContext.Provider>:
          <>
            {!pending&&<><div role="group" aria-label={tr("追加来源","Append source")} className="mb-4 flex gap-1 border-b border-ui pb-3">
              {(["conversation","file"] as const).map(value=><button key={value} type="button" aria-pressed={mode===value}
                className={`inline-flex min-h-11 items-center gap-2 rounded-lg border px-3 text-sm focus-visible:ring-2 focus-visible:ring-[var(--focus)] ${mode===value?"border-[var(--accent)] bg-[var(--accent-soft)] font-semibold text-accent":"border-ui text-secondary hover:bg-subtle"}`} onClick={()=>setMode(value)}>
                {value==="conversation"?<MessageSquareText className="h-4 w-4" aria-hidden="true"/>:<FileInput className="h-4 w-4" aria-hidden="true"/>}
                {value==="conversation"?tr("已有对话","Existing conversation"):tr("上传文件","Upload files")}</button>)}
            </div><p className="mb-4 text-xs text-secondary">{tr("原对话保留；只追加所选消息及附件，不带入笔记和标注。","Keep the original; append selected messages and attachments, not notes or annotations.")}</p></>}
            <div hidden={mode!=="file"||!!pending&&pending.kind!=="file"}>
              <AppendDialogContext.Provider value={controls}><AppendFileEntry target={target}/></AppendDialogContext.Provider>
            </div>
            {mode==="conversation"&&!pending&&<>
              <label className="mb-3 flex min-h-11 items-center gap-2 rounded-lg border border-ui bg-surface px-3">
                <Search className="h-4 w-4 shrink-0 text-secondary" aria-hidden="true"/>
                <input type="search" aria-label={tr("查找来源对话","Find source conversation")} placeholder={tr("搜索对话标题…","Search conversation titles…")}
                  className="min-w-0 flex-1 bg-transparent py-2 text-sm text-primary outline-none focus-visible:ring-2 focus-visible:ring-[var(--focus)]"
                  maxLength={200} value={query} onChange={e=>{setQuery(e.target.value);setPage(0);}}/>
              </label>
              {list.isError?<div role="alert" className="text-sm">{tr("未能读取对话。","Could not load conversations.")}<button className={action} onClick={()=>void list.refetch()}>{tr("重试","Retry")}</button></div>:
                list.isLoading?<p role="status" className="py-5 text-sm text-secondary">{tr("正在查找…","Searching…")}</p>:
                <ul aria-label={tr("来源对话","Source conversations")} className="divide-y divide-[var(--border)] border-y border-ui">
                  {list.data?.filter(row=>row.id!==target).map(row=><li key={row.id}><label className={`flex min-h-14 cursor-pointer items-start gap-3 rounded-md px-2 py-3 hover:bg-subtle ${selected===row.id?"bg-[var(--accent-soft)]":""}`}>
                    <input type="radio" name="append-source" checked={selected===row.id} onChange={()=>select(row.id)} className="mt-1 accent-[var(--accent)]"/>
                    <span className="min-w-0 text-sm"><span className="block break-words font-medium text-primary">{row.display_title||row.title}</span>
                      <span className="text-xs text-secondary">{tr(`${row.message_count} 条消息`,`${row.message_count} messages`)}</span></span>
                  </label></li>)}
                </ul>}
              {!list.isLoading&&!list.isError&&!list.data?.some(row=>row.id!==target)&&<p className="py-6 text-sm text-secondary">{tr("没有可追加的其他对话。可换个关键词，或上传文件。","No other conversations found. Try another search or upload files.")}</p>}
              {(page>0||list.data?.length===20)&&<nav aria-label={tr("来源对话分页","Source conversation pages")} className="mt-2 flex items-center justify-between">
                <button className={action} disabled={!page} onClick={()=>setPage(page-1)}>{tr("上一页","Previous")}</button>
                <span className="text-xs text-secondary">{page+1}</span>
                <button className={action} disabled={list.data?.length!==20} onClick={()=>setPage(page+1)}>{tr("下一页","Next")}</button>
              </nav>}
              <div className="sticky -bottom-5 -mx-5 mt-4 flex justify-end border-t border-ui bg-raised px-5 py-3">
                <button type="button" className={primary} disabled={!selected||busy||!!error} onClick={()=>void prepare()}>{tr("预览追加内容","Preview content")}</button>
              </div>
            </>}
            {pending&&!pending.importId&&pending.kind!=="file"&&<section className="space-y-3 py-3 text-sm">
              <p role="status" className="text-primary">{terminal?tr("来源准备未完成，尚未追加任何内容。","Preparation did not complete. Nothing was appended."):
                job.isError?tr("连接中断，准备任务已保留。","Connection interrupted. The preparation task is kept."):
                  tr("正在准备来源，可关闭弹窗，稍后继续。","Preparing source. You can close this dialog and return later.")}</p>
              {job.data&&job.data.total_items>0&&<p className="text-secondary">{job.data.processed_items} / {job.data.total_items}</p>}
              {terminal?<button className={action} onClick={choose}>{tr("重新选择来源","Choose another source")}</button>:
                job.isError?<button className={action} onClick={()=>void job.refetch()}>{tr("重新连接","Reconnect")}</button>:
                !pending.job&&!busy&&!error?<button className={action} onClick={()=>void prepare()}>{tr("核对原请求","Check original request")}</button>:null}
            </section>}
            {error&&<div role="alert" className="mt-3 text-sm text-[var(--danger)]"><p>{error}</p>
              {pending&&<button className={action+" mt-2"} disabled={busy} onClick={()=>void prepare()}>{tr("核对并重试","Check and retry")}</button>}</div>}
          </>}
      </div>
    </section>
  </div>,document.body);
}
