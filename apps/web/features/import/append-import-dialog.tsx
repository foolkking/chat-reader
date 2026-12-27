"use client";

import {useCallback, useEffect, useRef, useState} from "react";
import {createPortal} from "react-dom";
import {useQuery, useQueryClient} from "@tanstack/react-query";
import {FileInput, MessageSquareText, Search, X} from "lucide-react";
import {usePreferences} from "../../components/preferences-provider";
import {useDialogFocus} from "../../components/use-dialog-focus";
import {getCurrentOfflineRuntimeUserId} from "../../lib/auth-client";
import {discardAppendDraft} from "../../lib/append-selection";
import {authenticationGeneration, AUTH_GENERATION_CHANGED_EVENT, OFFLINE_ACCESS_LOCKED_EVENT} from "../../lib/offline-access";
import {appendImportApi, getConversations} from "../../lib/api";
import {AppendDialogContext, AppendFileEntry, AppendWorkspace, isAppendSourceRejected} from "./append-import-workspace";

const action="btn-secondary inline-flex min-h-11 items-center justify-center gap-2 rounded-lg px-3 text-sm disabled:opacity-50";
const primary="btn-primary inline-flex min-h-11 items-center justify-center gap-2 rounded-lg px-4 text-sm disabled:opacity-50";
const uuid=/^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i;
type Pending={key:string;source:string;importId?:string;legacyExportJob?:string;kind?:"file"};

/** One source-to-tail surface. Closing is not cancellation or new consent. */
export function AppendImportDialog({open,target,title,onClose}:{open:boolean;target:string;title:string;onClose:()=>void}){
  const [epoch,setEpoch]=useState(authenticationGeneration);
  useEffect(()=>{
    const reset=()=>{setEpoch(authenticationGeneration());onClose();};
    window.addEventListener(AUTH_GENERATION_CHANGED_EVENT,reset);
    window.addEventListener(OFFLINE_ACCESS_LOCKED_EVENT,reset);
    return()=>{window.removeEventListener(AUTH_GENERATION_CHANGED_EVENT,reset);window.removeEventListener(OFFLINE_ACCESS_LOCKED_EVENT,reset);};
  },[onClose]);
  const owner=getCurrentOfflineRuntimeUserId();
  return <DialogContent key={`${target}:${epoch}:${owner}`} {...{open,target,title,onClose,epoch,owner}}/>;
}

function DialogContent({open,target,title,onClose,epoch,owner}:{open:boolean;target:string;title:string;onClose:()=>void;epoch:number;owner:string|null}){
  const zh=usePreferences().resolvedLocale==="zh-CN",tr=(a:string,b:string)=>zh?a:b;
  const cache=useQueryClient();
  const root=useRef<HTMLDivElement>(null),close=useRef<HTMLButtonElement>(null),flight=useRef<AbortController|null>(null);
  const sourceMode=useRef<HTMLButtonElement>(null),pane=useRef<HTMLDivElement>(null),destination=useRef<HTMLParagraphElement>(null);
  const [mode,setMode]=useState<"conversation"|"file">("conversation"),[query,setQuery]=useState(""),[page,setPage]=useState(0);
  const [selected,select]=useState<string|null>(null),[pending,setPending]=useState<Pending|null>(null);
  const [ready,setReady]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState(""),[storageError,setStorageError]=useState(false);
  const store=`chat-reader:append-dialog:${owner??"local"}:${target}`;
  const live=()=>epoch===authenticationGeneration()&&owner===getCurrentOfflineRuntimeUserId();
  // Failed writes must not let an older stored receipt replace the live request on reopen.
  const unsaved=useRef<Pending|null|undefined>(undefined);
  const remember=useCallback((value:Pending|null)=>{
    setPending(value);
    try{if(value)sessionStorage.setItem(store,JSON.stringify(value));else sessionStorage.removeItem(store);unsaved.current=undefined;setStorageError(false);}
    catch{unsaved.current=value;setStorageError(true);}
  },[store]);
  useEffect(()=>()=>flight.current?.abort(),[store]);
  const probeStorage=useCallback(()=>{
    if(unsaved.current!==undefined){
      remember(unsaved.current);
      setReady(true);
      return;
    }
    try{
      const raw=sessionStorage.getItem(store);
      setStorageError(false);
      if(raw){
        const parsed=JSON.parse(raw) as Pending&{job?:string};
        if(!uuid.test(parsed.key)||!uuid.test(parsed.source)||parsed.importId&&!uuid.test(parsed.importId)
          ||parsed.job&&!uuid.test(parsed.job)||parsed.legacyExportJob&&!uuid.test(parsed.legacyExportJob)
          ||parsed.kind&&parsed.kind!=="file")throw Error();
        // Old builds first exported the whole conversation. Preserve that
        // in-flight task identity so the user can resume via native paging
        // without waiting for or downloading the obsolete export.
        const value:Pending={...parsed,legacyExportJob:parsed.legacyExportJob??parsed.job};
        delete (value as Pending&{job?:string}).job;
        setPending(value);
        if(value.kind==="file")setMode("file");
      }
    }catch{setStorageError(true);}
    setReady(true);
  },[remember,store]);
  useEffect(()=>{
    if(!open){setReady(false);return;}
    if(!ready)probeStorage();
  },[open,probeStorage,ready]);
  useDialogFocus({open,rootRef:root,initialFocusRef:close,onClose,
    restoreFocus:()=>Array.from(document.querySelectorAll<HTMLElement>("[data-reader-more-actions='true']")).find(el=>el.getClientRects().length)??null});
  useEffect(()=>{
    if(!open){select(null);return;}
    const dialog=root.current;
    if(!dialog)return;
    // Native focusout also fires when React removes a loading/retry button.
    // Never steal focus from a newly focused field or a nested dialog.
    const keepFocus=(event:FocusEvent)=>{
      const previous=event.target;
      if(event.relatedTarget||!(previous instanceof HTMLElement))return;
      queueMicrotask(()=>{
        if(document.activeElement===document.body&&dialog.getClientRects().length
          &&(!previous.isConnected||previous.matches(":disabled")))close.current?.focus({preventScroll:true});
      });
    };
    dialog.addEventListener("focusout",keepFocus);
    return()=>dialog.removeEventListener("focusout",keepFocus);
  },[open]);
  useEffect(()=>{
    const text=destination.current;
    if(!open||!text)return;
    const observer=new ResizeObserver(()=>{text.tabIndex=text.scrollHeight>text.clientHeight?0:-1;});
    observer.observe(text);
    return()=>observer.disconnect();
  },[open,title,zh]);
  useEffect(()=>{if(open&&!pending)pane.current?.scrollTo(0,0);},[open,pending]);
  const list=useQuery({queryKey:["append-source-conversations",epoch,query,page],
    enabled:open&&ready&&!pending&&mode==="conversation",retry:false,
    queryFn:({signal})=>getConversations({q:query,statusScope:"active",sort:"updated",direction:"desc",limit:20,offset:page*20},signal)});
  const sources=list.data?.filter(row=>row.id!==target);
  const canPreview=open&&ready&&!pending&&!busy&&!error&&mode==="conversation"&&!list.isError&&!list.isFetching
    &&!list.isPlaceholderData&&!!selected&&!!sources?.some(row=>row.id===selected);
  const staged=(id:string,key:string)=>{
    if(live())remember({key,source:target,kind:"file",importId:id});
  };
  const finish=()=>{
    discardAppendDraft(owner,pending?.importId);
    remember(null);
    // Let the Reader's existing revision/window owner reconcile new messages.
    for(const prefix of ["conversation","conversation-index","reader-turn-window","toc","conversations"])
      void cache.invalidateQueries({queryKey:[prefix]});
    onClose();
  };
  const choose=()=>{
    if(flight.current||!live())return;
    discardAppendDraft(owner,pending?.importId);
    remember(null);setError("");select(null);
    requestAnimationFrame(()=>{
      if(document.activeElement===document.body||document.activeElement===close.current)sourceMode.current?.focus();
    });
  };
  const prepare=async()=>{
    if(flight.current||!live()||!open||pending?.kind==="file"||pending?.importId||(!pending&&!canPreview))return;
    const ac=new AbortController();flight.current=ac;setBusy(true);setError("");
    const request={key:pending?.key??crypto.randomUUID(),source:pending?.source??selected!,
      ...(pending?.legacyExportJob?{legacyExportJob:pending.legacyExportJob}:{})};
    remember(request);
    try{
      const result=await appendImportApi.fromConversation(target,request.source,request.key,ac.signal);
      if(!live()||ac.signal.aborted)return;
      remember({...request,importId:result.id});
    }catch(e){
      if(!live()||ac.signal.aborted)return;
      if(isAppendSourceRejected(e)){
        remember(null);select(null);
        setError(tr("未能准备此来源，请重新选择或稍后重试。","Could not prepare this source. Choose another or retry later."));
      }else setError(tr("暂未确认准备结果。重试会核对同一请求，不会重复追加。","Preparation is unconfirmed. Retry checks the same request; it never appends twice."));
    }
    finally{if(flight.current===ac){flight.current=null;if(live()){setBusy(false);}}}
  };
  if(typeof document==="undefined")return null;
  const controls={staged,done:finish,choose,target,uploadKey:pending?.kind==="file"?pending.key:undefined,
    receiving:(key:string)=>remember({key,source:target,kind:"file"}),rejected:()=>remember(null)};
  return createPortal(<div ref={root} hidden={!open} tabIndex={-1} role="dialog" aria-modal="true" aria-labelledby="append-dialog-title"
    className={`${open?"flex":"hidden"} fixed inset-0 z-[270] items-end justify-center bg-[var(--overlay)] outline-none sm:items-center sm:p-5`}>
    <div aria-hidden="true" data-dialog-backdrop className="absolute inset-0" onClick={onClose}/>
    <section className="relative flex max-h-[90dvh] w-full min-w-0 flex-col overflow-hidden rounded-t-2xl border border-ui bg-raised shadow-2xl sm:max-h-[min(88dvh,48rem)] sm:max-w-2xl sm:rounded-xl">
      <header className="grid shrink-0 grid-cols-[minmax(0,1fr)_auto] gap-x-3 gap-y-1 border-b border-ui px-5 py-3">
        <h2 id="append-dialog-title" className="text-lg font-semibold text-primary">{tr("追加内容","Append content")}</h2>
        <button ref={close} type="button" className={action+" row-span-2 w-11 self-start px-0"} onClick={onClose} aria-label={tr("关闭追加弹窗","Close append dialog")}><X className="h-4 w-4" aria-hidden="true"/></button>
        <p ref={destination} className="max-h-10 overflow-auto overscroll-contain text-sm text-secondary [overflow-wrap:anywhere]">{tr("追加到末尾：","Append to the end of: ")}<span className="font-medium text-primary">{title}</span></p>
      </header>
      <div ref={pane} className="min-h-0 flex-1 scroll-pb-20 scroll-pt-3 overflow-y-auto overscroll-contain p-5">
        {storageError&&<div className="mb-3 text-sm text-secondary" role="status"><p>{tr("浏览器无法读取或保存追加进度。仍可预览，刷新前请先核对任务记录。","This browser cannot read or save append progress. You can still preview. Check Tasks before refreshing.")}</p><button type="button" className={action+" mt-2"} disabled={busy} onClick={()=>setReady(false)}>{tr("重试读取本机进度","Retry local progress read")}</button></div>}
        {error&&<div role="alert" className="mb-3 text-sm text-[var(--danger)]"><p>{error}</p>
          {pending&&<button className={action+" mt-2"} disabled={busy} onClick={()=>void prepare()}>{tr("核对并重试","Check and retry")}</button>}</div>}
        {!ready?<p role="status">{tr("读取上次进度…","Loading saved progress…")}</p>:pending?.importId?
          <AppendDialogContext.Provider value={controls}><AppendWorkspace id={pending.importId}/></AppendDialogContext.Provider>:
          <>
            {!pending&&<><div role="group" aria-label={tr("追加来源","Append source")} className="mb-4 flex gap-1 border-b border-ui pb-3">
              {(["conversation","file"] as const).map(value=><button key={value} ref={mode===value?sourceMode:undefined} type="button" aria-pressed={mode===value}
                className={`inline-flex min-h-11 items-center gap-2 rounded-lg border px-3 text-sm focus-visible:ring-2 focus-visible:ring-[var(--focus)] ${mode===value?"border-[var(--accent)] bg-[var(--accent-soft)] font-semibold text-accent":"border-ui text-secondary hover:bg-subtle"}`} onClick={()=>{if(mode!==value){select(null);setMode(value);}}}>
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
                  maxLength={200} value={query} onChange={e=>{select(null);setQuery(e.target.value);setPage(0);}}/>
              </label>
              {list.isError?<div role="alert" className="text-sm">{tr("未能读取对话。","Could not load conversations.")}<button className={action} onClick={()=>void list.refetch()}>{tr("重试","Retry")}</button></div>:
                list.isLoading?<p role="status" className="py-5 text-sm text-secondary">{tr("正在查找…","Searching…")}</p>:
                <ul aria-label={tr("来源对话","Source conversations")} className="divide-y divide-[var(--border)] border-y border-ui">
                  {sources?.map(row=><li key={row.id}><label className={`flex min-h-14 cursor-pointer items-start gap-3 rounded-md px-2 py-3 hover:bg-subtle ${selected===row.id?"bg-[var(--accent-soft)]":""}`}>
                    <input type="radio" name="append-source" checked={selected===row.id} onChange={()=>{select(row.id);setError("");}} className="mt-1 accent-[var(--accent)]"/>
                    <span className="min-w-0 text-sm"><span className="block break-words font-medium text-primary">{row.display_title||row.title}</span>
                      <span className="text-xs text-secondary">{tr(`${row.message_count} 条消息`,`${row.message_count} messages`)}</span></span>
                  </label></li>)}
                </ul>}
              {!list.isLoading&&!list.isError&&!sources?.length&&<p className="py-6 text-sm text-secondary">{tr("没有可追加的其他对话。可换个关键词，或上传文件。","No other conversations found. Try another search or upload files.")}</p>}
              {(page>0||list.data?.length===20)&&<nav aria-label={tr("来源对话分页","Source conversation pages")} className="mt-2 flex items-center justify-between">
                <button className={action} disabled={!page} onClick={()=>{select(null);setPage(page-1);}}>{tr("上一页","Previous")}</button>
                <span className="text-xs text-secondary">{page+1}</span>
                <button className={action} disabled={list.data?.length!==20} onClick={()=>{select(null);setPage(page+1);}}>{tr("下一页","Next")}</button>
              </nav>}
              <div className={`sticky -bottom-5 -mx-5 mt-4 flex justify-end border-t border-ui bg-raised px-5 py-3 ${canPreview?"":"[@media(max-height:440px)]:static"}`}>
                {/* A radio group is a single Tab stop. Keep a stable final stop for the modal focus loop. */}
                <button type="button" className={primary} aria-disabled={!canPreview} onClick={()=>void prepare()}>{tr("预览追加内容","Preview content")}</button>
              </div>
            </>}
            {pending&&!error&&pending.kind!=="file"&&<section className="space-y-3 py-3 text-sm">
              <p role="status" className="text-primary">{busy?tr("正在读取来源目录…","Reading the source index…"):
                pending.legacyExportJob
                  ?tr("检测到旧版完整导出任务；新流程只读取消息索引，不会等待或下载该导出。","A legacy full-export task was found. The new flow reads only the message index and will not wait for or download that export.")
                  :tr("准备结果尚未确认；重试会核对同一请求，不会重复追加。","Preparation is unconfirmed. Retry checks the same request; it never appends twice.")}</p>
              {!busy&&<button className={action} onClick={()=>void prepare()}>{tr("核对原请求","Check original request")}</button>}
            </section>}
          </>}
      </div>
    </section>
  </div>,document.body);
}
