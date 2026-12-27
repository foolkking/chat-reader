// Isolated content world. No Reader credentials, storage permission use or external message bridge here.
(() => {
  // Generated labels in stored Markdown must not change the source digest when
  // the same account switches browser language. Interface language is separate.
  globalThis.ChatExportI18n.setLocale("en");
  const pathId=()=>location.pathname.match(/^\/(?:g\/[\w-]+\/)?c\/([\w-]+)\/?$/)?.[1];
  const leaf=ReaderPageIndex.leaf;
  const source=globalThis.ChatExportSourceDOM, generating=source.generating;
  const text=(cn,en)=>navigator.language.startsWith("zh")?cn:en;
  let cancelCapture=null,probeCache=null,probeController=null;
  const idOK=s=>typeof s==="string"&&/^[\w-]{1,128}$/.test(s);
  const problem=(code,message)=>Object.assign(Error(message),{code});
  function wire(ticket,onProgress,onDisconnect){
    const port=chrome.runtime.connect({name:"reader:"+ticket});let pending=null,dead=false,stopping,ack;
    const interrupted=()=>problem("CAPTURE_INTERRUPTED","Reader connection closed");
    port.onDisconnect.addListener(()=>{dead=true;ack?.();onDisconnect();pending?.reject(interrupted());});
    port.onMessage.addListener(m=>{if(m.op==="source-stopped"){ack?.();return;}if(m.op==="progress"){onProgress(m.step);return;}
      if(m.op==="static-text"){
        if(pending?.op!=="static"||typeof m.value!=="string"||m.value.length>65536){port.disconnect();return;}
        pending.parts.push(m.value);return;
      }
      if(pending){const p=pending;pending=null;
        if(p.op==="static"&&m.static)m.static.body=p.parts.join("");
        m.error?p.reject(Error(m.error)):p.resolve(m);}});
    return {observe:step=>{if(!dead&&!stopping)try{port.postMessage({op:"observe",step});}catch{/* Disconnected host retains its last delivered sample. */}},
      send:m=>new Promise((resolve,reject)=>{if(dead||pending||stopping)return reject(interrupted());pending={resolve,reject,op:m.op,parts:[]};port.postMessage(m)}),
      stop:diagnostic=>{if(dead)return Promise.resolve();if(!stopping){
        // Independent acknowledgement: a stop may race an ordinary write. Never mistake its ACK for a row/finish ACK.
        stopping=new Promise(resolve=>{const timer=setTimeout(resolve,2500);ack=()=>{clearTimeout(timer);resolve();};
          try{port.postMessage({op:"source-stop",diagnostic});}catch{ack();}});
        pending?.reject(interrupted());pending=null;
      }return stopping;},
      close:()=>{if(dead)return;dead=true;ack?.();pending?.reject(interrupted());pending=null;port.disconnect();}};
  }
  async function capture(onStart,excerpt=false,batch=null,onProgress=()=>{},automatic=false){
    const id=batch?.id||pathId(),route=location.pathname,controller=new AbortController(),version=ReaderPageIndex.sample();
    const check=()=>{controller.signal.throwIfAborted();batch?.check();if(location.pathname!==route||(!batch||pathId()===id)&&(generating()||version!==ReaderPageIndex.sample()))throw problem("SOURCE_BRANCH_UNVERIFIED",text("对话或分支发生变化，请重新保存。","Conversation or branch changed. Save again."));};
    cancelCapture=()=>controller.abort();
    check();if(batch)await batch.assert();
    const start=batch||await chrome.runtime.sendMessage({kind:excerpt?"start-append":automatic?"start-recovery":"start",path:route,
      visibleAtStart:document.visibilityState==="visible"});check();
    if(!start?.ticket){const e=Error(text("未开始保存。请在侧栏核对目标、连接和实例是否支持网页保存。","Save did not start. Check destination, connection and capture support in the panel."));
      e.displayState=start?.state||(["reconnect","unavailable"].includes(start?.error)?start.error:null);throw e;}
    onStart(start.attempt);
    let stage="source",transferred=false;
    const port=wire(start.ticket,p=>{stage=p.stage;onProgress(p);},()=>controller.abort(problem("CAPTURE_INTERRUPTED","Reader connection closed")));
    const reporter=ReaderProgress.throttle(step=>{stage=step.stage;port.observe(step);onProgress(step);});
    const stop=e=>{reporter.flush();return port.stop(ReaderProgress.sourceDiagnostic(e,stage));};
    cancelCapture=(reason=new DOMException("Capture cancelled","AbortError"))=>{controller.abort(reason);if(!transferred)void stop(reason);};
    const guard=()=>{try{check();}catch(e){cancelCapture?.(e);}};
    const watch=new MutationObserver(()=>{if(generating()||location.pathname!==route)guard();});watch.observe(document.documentElement,{childList:true,subtree:true,attributes:true,attributeFilter:["data-current-node-id","data-testid"]});
    const pageLeft=()=>cancelCapture?.(problem("SOURCE_BRANCH_UNVERIFIED","Source document closed"));
    addEventListener("popstate",guard);addEventListener("pagehide",pageLeft);const clock=setInterval(guard,500);
    let owner;
    const request=sourceRequest(controller,check,step=>reporter.update(step),async session=>{
      await batch?.validate(session);
      const verified=await workspace?.scope(session).catch(()=>null);
      if(owner&&verified!==owner)throw problem("SOURCE_BRANCH_UNVERIFIED","Source changed");
      owner=verified;
      if(automatic||start.verifyOwner)await port.send({op:"verify-source",scope:owner});
    });
    try{
      await port.send({op:"hello"});
      reporter.update({stage:"source",pages:1});
      const api=globalThis.FastTextExporter,data=await readBranch(id,controller,request,check,step=>reporter.update(step),!!batch);
      check();if(!batch||pathId()===id)verifyVisible(data);
      const lineage=data.source==="conversation-tree"?"tree":"list";
      let messages;
      // Keep selection metadata only. The Blob-backed provider owns full
      // bodies, which are read for search/preview or one selected message.
      if(excerpt){messages=[];for await(const m of data.rows()){
        source.remember(m);check();messages.push({id:m.id,role:m.role,title:ReaderExcerpt.snippet(ReaderVisible(m,api).body)});
      }}
      const preview=async(m,signal)=>{signal?.throwIfAborted();check();const row=await data.row(m.id);signal?.throwIfAborted();check();
        if(!row)throw Error("Source message unavailable");return ReaderVisible(row,api).body;};
      const selectionOptions={extended:start.extendedSelection===true};
      const chosen=excerpt?await ReaderExcerpt.choose(messages,data.title,preview,controller.signal,selectionOptions):null;
      check();
      const selection=chosen?ReaderExcerpt.selected(messages,chosen,lineage==="tree",selectionOptions):null;
      const items=selection?(async function*(){for(const entry of selection){
        check();const row=await data.row(entry.row.id);if(!row)throw Error("Source message unavailable");
        yield {row,question:entry.question};
      }})():null;
      let branch;
      if(!excerpt&&owner&&lineage==="tree"&&data.branch&&data.ids?.size){
        const bytes=new TextEncoder().encode(JSON.stringify([id,data.branch,[...(data.identities||data.ids)]]));
        branch=Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",bytes)),b=>b.toString(16).padStart(2,"0")).join("");
      }
      let snapshot=null;
      if(!excerpt)try{snapshot=await ReaderSourceFile.fingerprint(data,owner,0,check);}catch{
        // Freshness is optional evidence, never a reason to weaken (or prevent)
        // the existing complete package/branch validation.
        check();
      }
      await port.send({op:"header",id,title:data.title,lineage:excerpt?"list":lineage,scope:owner,branch,snapshot});
      const verifyOwner=async()=>{if((start.verifyOwner||automatic)&&(!owner||await workspace.current()!==owner))throw problem("SOURCE_BRANCH_UNVERIFIED","Source changed");};
      await sendMessages({api,data,id,excerpt,items,selectedCount:selection?.length,request,controller,check,port,textOnly:!!start.textOnly,reporter,batch,verifyOwner});
      transferred=true;
      if(excerpt){check();const r=await chrome.runtime.sendMessage({kind:"open-append",path:route,attempt:start.attempt,afterCapture:true});
        if(!r?.ok)throw Error(text("已交给 Reader，可在资料库任务中继续。","Received by Reader. Continue from library tasks."));}
    }catch(e){
      if(!transferred)await stop(controller.signal.aborted?controller.signal.reason:e);
      throw e;
    }finally{try{reporter.flush();}finally{reporter.close();watch.disconnect();clearInterval(clock);removeEventListener("popstate",guard);removeEventListener("pagehide",pageLeft);controller.abort();port.close();}}
  }
  // Read only the explicitly opened conversation using the existing bounded Fork adapter.
  function sourceRequest(controller,check,report=()=>{},validateSession){
    let sourceBytes=0,sourcePages=0;
    return async(input,opts={})=>{
      check();const u=new URL(input,location.origin),local=u.origin===location.origin;
      if(u.protocol!=="https:"||u.username||u.password||(!local&&!/(?:^|\.)(?:oaiusercontent\.com|oaistatic\.com|openai\.com)$/.test(u.hostname)))throw Error("Unsupported media origin");
      const netFail=()=>{controller.signal.throwIfAborted();throw problem("NETWORK_UNAVAILABLE","Source connection interrupted.");};
      const response=await fetch(u,{...opts,...(!local?{credentials:"omit",headers:{}}:{}),cache:"no-store",redirect:"error",signal:controller.signal,referrerPolicy:"no-referrer"}).catch(netFail);
      async function readerFile(pages){
        if(!response.body)throw problem("SOURCE_FORMAT_INVALID",text("来源没有返回对话正文。","The source returned no conversation body."));
        const total=contentLength(response.headers);let done=0;
        report({stage:"source",pages,done,total,sourceBytes,sourcePages});
        const stream=response.body.pipeThrough(new TransformStream({transform(bytes,out){
          controller.signal.throwIfAborted();done+=bytes.byteLength;sourceBytes+=bytes.byteLength;
          report({stage:"source",pages,done,total,sourceBytes,sourcePages});out.enqueue(bytes);
        }}));
        const file=await new Response(stream).blob().catch(netFail);sourcePages++;
        report({stage:"source",pages,done,total,sourceBytes,sourcePages});return file;
      }
      return {ok:response.ok,status:response.status,headers:response.headers,body:response.body,
        json:async()=>{const value=await response.json();if(local&&u.pathname==="/api/auth/session"&&validateSession)await validateSession(value);return value;},
        blob:()=>response.blob(),readerFile};
    };
  }
  function contentLength(headers){return !headers?.get("Content-Encoding")?Number(headers?.get("Content-Length"))||undefined:undefined;}
  function readBranch(id,controller,request,check,report,batch=false,checkpoint,navigation=false){const marker=batch?undefined:leaf();return FastTextExporter.loadConversation({id,leafId:marker,fetch:request,
    signal:controller.signal,retainRaw:false,sourcePaths:true,readerSource:ReaderSourceFile.conversation(id,marker,check,report,checkpoint,navigation)});}
  function verifyVisible(data){
    if(!source.verify(data))throw problem("SOURCE_BRANCH_UNVERIFIED",text("无法确认当前分支。","Current branch could not be verified."));
  }
  async function sendMessages({api,data,id,excerpt,items,selectedCount,request,controller,check,port,textOnly,reporter,batch,verifyOwner}){
      const sourceWarnings=ReaderProgress.contentWarnings(data,textOnly);
      const paths=new Map(),images=new Set(),losses={files:0,interactions:sourceWarnings,links:0};let partial=losses.interactions>0;
      const slots=Number(navigator.deviceMemory)>=4?2:1;let unidentified=false;
      let messageCount=0,fileCount=0,textBytes=0,assetBytes=0,filesStarted=0,filesSucceeded=0,filesFailed=0;
      const discovered=new Set(),encoder=new TextEncoder();
      const counters=()=>({messageCount,textBytes,assetBytes,filesStarted,filesSucceeded,filesFailed,filesDiscovered:discovered.size});
      const observe=value=>reporter.update({...counters(),...value});
      // The offscreen host hashes URL.href. Use that same identity here for
      // equivalent spellings of a URL without discarding the original labels.
      const resourceKey=(m,info)=>info.url?m.id+":"+(api.pictureUrl(info.ref)||info.ref):info.sandbox?m.id+":"+info.ref:info.ref;
      async function prepareResource(ref,info,m){
        const identity=resourceKey(m,info);
        if(paths.has(identity))return {identity};
        if(!discovered.has(identity)){discovered.add(identity);filesStarted++;}
        observe({stage:"asset",files:filesStarted,done:0});
        if(info.url&&!api.pictureUrl(ref))return {identity};
        if(info.url&&new URL(ref).origin==="https://images.openai.com"){
          const value=(await port.send({op:"card-image",id:m.id,url:ref})).image;check();
          assetBytes+=value?.bytes||0;
          if(value?.path){paths.set(identity,value.path);images.add(value.path);filesSucceeded++;fileCount++;
            observe({stage:"asset",files:fileCount,done:value.bytes,total:value.bytes});}
          return {identity};
        }
        const options={conversationId:id,fetch:request,signal:controller.signal,concurrency:1,streamMedia:true};
        let file;
        if(info.url){
          try{const response=await request(ref,{credentials:"omit"});if(response.ok)file={fileId:"ui-image",ext:"bin",stream:response.body,headers:response.headers};}
          catch{check();}
        }else file=info.sandbox?(await api.downloadSandboxFiles({...options,items:[{messageId:m.id,path:ref,written:info.written||info.src?.slice(8)}]}))[0]:
          (await api.downloadFiles({...options,ids:[ref]}))[0];
        if(!file?.stream)return {identity};
        if(info.image&&/^(?:text\/html|application\/(?:json|xhtml))/i.test(file.headers.get("Content-Type")||"")){
          await file.stream.cancel().catch(()=>{});return {identity};
        }
        const bytes=await crypto.subtle.digest("SHA-256",new TextEncoder().encode(identity));
        const prefix=[...new Uint8Array(bytes)].map(x=>x.toString(16).padStart(2,"0")).join("").slice(0,20);
        return {identity,prefix,file};
      }
      async function writeResource({identity,prefix,file},info){
        if(paths.has(identity)){await file?.stream.cancel();return paths.get(identity);}
        if(!file){paths.set(identity,null);partial=true;losses.files++;filesFailed++;observe({stage:"asset",files:filesStarted,done:0});return null;}
        const reader=file.stream.getReader(),total=contentLength(file.headers),first=[];let done=0,opened=false;
        observe({stage:"asset",files:++fileCount,done,total});
        const failed=()=>{paths.set(identity,null);partial=true;losses.files++;filesFailed++;observe({stage:"asset",files:fileCount,done,total});};
        async function next(){try{const part=await reader.read();if(!part.done)assetBytes+=part.value.byteLength;return part;}catch(e){
          controller.signal.throwIfAborted();if(opened)await port.send({op:"dropAsset"});failed();return null;}}
        try{
          let prefixSize=0,part;
          do{part=await next();if(!part)return null;if(!part.done){first.push(part.value);prefixSize+=part.value.length;}}
          while(!part.done&&prefixSize<(info.image?1024:12));
          let ext=file.ext||"bin";
          if(info.image){
            const prefix=new Blob(first.map(x=>x.subarray(0,1024))).slice(0,1024);
            const actual=await api.imageExtension(prefix,file.headers.get("Content-Type"));
            if(!actual){failed();return null;}
            if(actual!=="bin")ext=actual;
          }
          const rawname=api.archiveName(info.name||`${file.fileId}.${ext}`);
          const path="assets/"+prefix+"-"+rawname;await port.send({op:"asset",path,...(info.owner?{id:info.owner}:{})});opened=true;
          async function write(chunk){for(let pos=0;pos<chunk.length;pos+=196608){
            check();const bytes=chunk.subarray(pos,pos+196608);
            let s="";for(let k=0;k<bytes.length;k+=8192)s+=String.fromCharCode(...bytes.subarray(k,k+8192));
            await port.send({op:"chunk",data:btoa(s)});done+=bytes.length;observe({stage:"asset",files:fileCount,done,total});
          }}
          for(const bytes of first)await write(bytes);
          while(!part.done){part=await next();if(!part)return null;if(!part.done)await write(part.value);}
          if(total!==undefined&&total!==done){await port.send({op:"dropAsset"});failed();return null;}
          await port.send({op:"endAsset"});paths.set(identity,path);if(info.image)images.add(path);
          filesSucceeded++;observe({stage:"asset",files:fileCount,done,total});return path;
        }finally{await reader.cancel().catch(()=>{});reader.releaseLock();}
      }
      let native;
      try{for await(const entry of items??data.rows()){
        observe({stage:"messages",done:messageCount,total:selectedCount});
        const m=items?entry.row:entry;
        source.remember(m);
        check();if(!idOK(m.id))throw Error("Invalid message identity");
        let visible=globalThis.ReaderVisible(m,api);const assets=new Set(), jobs=new Map();
        const cards=m.dil?api.cardResources(m):[],pictures=[];
        for(const info of cards){
          jobs.set(info.src,info);
          if(textOnly||!info.image)continue;
          const target=await writeResource(await prepareResource(info.ref,info,m),{...info,owner:m.id});check();
          if(target){assets.add(target);images.add(target);pictures.push([info.src,target]);}
        }
        if(m.dil){
          observe({stage:"card-text"});reporter.flush();
          // Chrome's runtime transport is not an unbounded structured-clone
          // channel. Compiled-only messages must not acquire a new per-row cap.
          const input=JSON.stringify({dil:m.dil,contentReferences:m.contentReferences||[],pictures});
          await port.send({op:"static-open",id:m.id});
          for(let pos=0;pos<input.length;){
            check();let end=Math.min(input.length,pos+65536);
            if(end<input.length&&/[\ud800-\udbff]/.test(input[end-1]))end--;
            await port.send({op:"static-data",value:input.slice(pos,end)});pos=end;
          }
          const value=(await port.send({op:"static"})).static;check();
          if(!value||typeof value.body!=="string"||!Array.isArray(value.assets))throw problem("SOURCE_ATTACHMENT_FAILED","Static capture unavailable");
          visible={body:api.normalizeText(value.body,{escapeHtml:true}).md,missing:!!value.missing};
          for(const path of value.assets){assets.add(path);images.add(path);discovered.add(path);}
          assetBytes+=value.bytes;filesStarted+=value.assets.length;filesSucceeded+=value.assets.length;fileCount+=value.assets.length;
          observe({stage:"asset",files:fileCount,done:value.bytes,total:value.bytes});
        }
        let body=visible.body;
        if(m.nativeWidgets?.length){
          if(textOnly){for(const ref of m.nativeWidgets)body=api.nativePicture(body,ref.index,"");}
          else{
          observe({stage:"native",done:0,total:m.nativeWidgets.length});reporter.flush();
          if(pathId()===id&&!native)native=ReaderStaticDOM.session(source,{signal:controller.signal,check,waitForForeground:!batch,
            order:()=>data.messageOrder?.()||new Map(),progress:p=>observe({stage:p.waiting?"native-wait":"native",done:p.captured,total:p.total})});
          const shots=native?await native.capture(m):
            m.nativeWidgets.map(ref=>({index:ref.index,missing:true}));
          for(const shot of shots){
            if(shot.missing)visible.missing=true;
            if(!shot.blob){body=api.nativePicture(body,shot.index,"[Interactive visualization unavailable]");continue;}
            const identity=`native:${m.id}:${shot.index}`;
            discovered.add(identity);filesStarted++;
            const digest=await crypto.subtle.digest("SHA-256",encoder.encode(identity));
            const prefix=Array.from(new Uint8Array(digest),b=>b.toString(16).padStart(2,"0")).join("").slice(0,20);
            const target=await writeResource({identity,prefix,file:{fileId:"native-interaction",ext:"png",stream:shot.blob.stream(),
              headers:new Headers({"Content-Length":String(shot.blob.size)})}},{image:true});
            let replacement="[Interactive visualization unavailable]";
            if(target){assets.add(target);replacement=`![Native interactive visualization](${target})`;}
            if(shot.text?.trim())replacement+="\n\n"+api.normalizeText(shot.text,{escapeHtml:true}).md;
            body=api.nativePicture(body,shot.index,replacement);
          }
          }
        }
        if(visible.missing)partial=true;
        for(const a of m.images||[])jobs.set("asset:"+a.fileId,{ref:a.fileId,image:true});
        for(const a of m.attachments||[])jobs.set("attachment:"+a.fileId,{ref:a.fileId,name:a.name});
        for(const a of m.tables||[])jobs.set("datatable:"+a.fileId,{ref:a.fileId,name:(a.title||"table")+".csv"});
        const plan=ReaderVisible.assetPlan(body,jobs,api,assets);
        const entries=[...jobs];
        for(let i=0;!textOnly&&i<entries.length;){
          // The offscreen host has one request/ack channel. Images from a
          // plain carousel use it too. Only source HTTP reads may overlap.
          const group=entries.slice(i,i+slots);
          if(group.length>1&&group.some(([,v])=>v.url))group.length=1;
          i+=group.length;
          if(group.some(([,v])=>!paths.has(resourceKey(m,v))))
            observe({stage:"asset",files:fileCount+1,done:0});
          const files=await Promise.all(group.map(([,v])=>prepareResource(v.ref,v,m))).catch(e=>{
            controller.signal.throwIfAborted();if(e.code==="NETWORK_UNAVAILABLE")throw e;
            throw problem("SOURCE_ATTACHMENT_FAILED","Source attachment could not be prepared.");
          });
          for(let k=0;k<group.length;k++){
            const [,info]=group[k],target=await writeResource(files[k],info);
            plan.set(info,target);
            if(target)assets.add(target);
          }
        }
        body=plan.render(textOnly,losses);
        partial||=losses.links>0;
        if(!textOnly&&m.needsAssets&&(m.dil?api.unidentifiedAssets(m,cards):m.unidentifiedAsset!==false)){partial=true;unidentified=true;losses.files++;}
        if(visible.missing||m.needsUI&&!m.dil){partial=true;losses.interactions++;}
        const row={id:m.id,...(!excerpt?{sourcePath:m.sourcePath}:entry.question?{question:entry.question}:{}),role:m.role,at:Number.isFinite(m.createTime)?new Date(m.createTime*1000).toISOString():null,assets:[...assets]};
        await port.send({op:"message-start",row});
        for(let pos=0;pos<body.length;){
          let end=Math.min(body.length,pos+65536);
          if(end<body.length&&body.charCodeAt(end-1)>=0xd800&&body.charCodeAt(end-1)<=0xdbff)end--;
          check();await port.send({op:"text",value:body.slice(pos,end)});pos=end;
        }
        await port.send({op:"message-end"});messageCount++;
        // Encode in the same bounded chunks as transport; do not allocate a
        // second full UTF-8 copy for a multi-megabyte reply merely to count it.
        for(let pos=0;pos<body.length;){
          let end=Math.min(body.length,pos+65536);
          if(end<body.length&&body.charCodeAt(end-1)>=0xd800&&body.charCodeAt(end-1)<=0xdbff)end--;
          textBytes+=encoder.encode(body.slice(pos,end)).byteLength;pos=end;
        }
        observe({stage:"messages",done:messageCount,total:selectedCount});
      }}finally{if(native){if(!controller.signal.aborted){observe({stage:"restore"});reporter.flush();}await native.close();}}
      // A lazy provider discovers warnings while rows are consumed; a parsed
      // provider already supplied them above. Count both exactly once.
      losses.interactions+=Math.max(0,ReaderProgress.contentWarnings(data,textOnly)-sourceWarnings);
      partial||=losses.interactions>0;
      observe({stage:"messages",done:messageCount,total:messageCount,filesTotal:discovered.size,unresolvedResources:losses.files});
      reporter.flush();check();if(batch)await batch.assert();if(!batch||pathId()===id)verifyVisible(data);await verifyOwner();check();
      await port.send({op:"finish",partial,losses,coverage:{version:1,files:filesFailed,unidentified},images:[...images]});
  }
  const save=async(onStart,excerpt,batch,onProgress,automatic)=>{probeController?.abort();if(cancelCapture)throw Error("Capture in progress.");
    try{await capture(onStart,excerpt,batch,onProgress,automatic);}finally{cancelCapture=null;}};
  const workspace=globalThis.ReaderWorkspace?.({capture:save,busy:()=>!!cancelCapture});
  ReaderOverlay({busy:()=>!!cancelCapture,read:async(controller,onProgress=()=>{})=>{
    const route=location.pathname,id=pathId();if(!id)throw Error("No conversation");
    const version=ReaderPageIndex.sample(true);
    const changed=()=>problem("SOURCE_BRANCH_UNVERIFIED","Source changed");
    function check(){
      controller.signal.throwIfAborted();
      if(location.pathname!==route||ReaderPageIndex.revision()!==version)throw changed();
    }
    function verifyVersion(full=false){check();if(ReaderPageIndex.sample(full)!==version)throw changed();}
    // The parser owns a frozen Blob. Poll cancellation/revision inside it; fingerprint
    // the live transcript at each request, after branch selection and before publishing.
    let deadline=performance.now()+10;
    function checkpoint(checkedBytes,checkTotal,page){
      if(performance.now()<deadline)return;
      if(page!==undefined)onProgress({stage:"index",pages:page,checkedBytes,checkTotal});
      const turn=globalThis.scheduler?.yield?.()??new Promise(resolve=>setTimeout(resolve,0));
      return turn.then(()=>{check();deadline=performance.now()+10;});
    }
    const started=performance.now(),cost={sourceBytes:0,sourcePages:0,rows:0,indexConversions:0,bodyReads:0,chapterParses:0,fileReads:0};
    let owner;
    const request=sourceRequest(controller,()=>verifyVersion(true),step=>{
      if(step.sourceBytes!==undefined)cost.sourceBytes=step.sourceBytes;
      if(step.sourcePages!==undefined)cost.sourcePages=step.sourcePages;
      onProgress(step);
    },session=>{owner=globalThis.ReaderAttachments?.sessionIdentity(session);});
    const data=await readBranch(id,controller,(...args)=>{onProgress({stage:"source"});return request(...args);},check,onProgress,false,checkpoint,true);
    verifyVersion(true);if(source.identities().some(key=>!(data.identities||data.ids).has(key)))throw changed();
    const rows=[];let count=0;
    onProgress({stage:"messages",done:0});
    for await(const m of data.indexRows()){
      check();rows.push({id:m.id,role:m.role,title:m.title,hasFiles:m.hasFiles,alias:m.sourcePath?.at(-1)});
      if(++count%32===0)onProgress({stage:"messages",done:count});
      const pause=checkpoint();if(pause)await pause;
    }
    onProgress({stage:"messages",done:count});verifyVersion(true);
    if(!source.bindNavigation(data,rows))throw changed();verifyVersion(true);
    Object.assign(cost,{rows:count,indexConversions:data.cost.conversions,indexMs:performance.now()-started});
    ReaderPageIndex.recordSource(cost);
    async function loadBody(id,signal){
      signal?.throwIfAborted();verifyVersion();cost.bodyReads++;const row=await data.row(id);signal?.throwIfAborted();verifyVersion();
      if(!row)throw Error("Message unavailable");const body=ReaderVisible(row,FastTextExporter).body||"";
      ReaderPageIndex.corroborate(row,body);return body;
    }
    return {rows,branch:data.branch,complete:!data.warnings?.length,loadBody,
      loadChapters:async(id,signal)=>{const body=await loadBody(id,signal);signal?.throwIfAborted();cost.chapterParses++;return ReaderPageIndex.headings(body);},
      loadFiles:async(id,signal)=>{
        signal?.throwIfAborted();verifyVersion();cost.fileReads++;const m=await data.rawMessage(id);
        signal?.throwIfAborted();verifyVersion();if(!m)throw Error("Message unavailable");
        return globalThis.ReaderAttachments?ReaderAttachments.list(m):ReaderPageIndex.assetFiles(FastTextExporter.assetsOf(m));
      },downloadFile:async(messageId,file,downloadController)=>{
        const signal=downloadController.signal;
        const current=()=>{signal.throwIfAborted();verifyVersion(true);};
        current();const raw=await data.rawMessage(messageId);current();
        const target=ReaderAttachments.list(raw).find(f=>f.download?.kind===file.download?.kind&&f.download?.ref===file.download?.ref);
        if(!target||!owner)throw Error("source-changed");
        const value=await ReaderAttachments.resolve({file:target,messageId,conversationId:id,signal,check:current,
          request:sourceRequest(downloadController,current),validateSession:session=>{
            if(ReaderAttachments.sessionIdentity(session)!==owner)throw Error("source-changed");
          }});
        current();const result=await chrome.runtime.sendMessage({kind:"source-attachment-download",path:route,...value});
        if(!result?.ok)throw Error(result?.error==="changed"?"source-changed":"unavailable");
        return result;
      }};
  }});
  async function probeCurrent(prefixAt,{force=false}={}){
    if(cancelCapture||generating())return null;
    const path=location.pathname,version=ReaderPageIndex.sample(true),id=pathId();if(!id)return null;
    if(!force&&probeCache?.path===path&&probeCache.version===version&&probeCache.prefixAt===prefixAt&&Date.now()-probeCache.at<60000)return probeCache.value;
    probeController?.abort();const controller=probeController=new AbortController();let owner;
    const check=()=>{controller.signal.throwIfAborted();if(cancelCapture||generating()||location.pathname!==path||ReaderPageIndex.revision()!==version)throw problem("SOURCE_BRANCH_UNVERIFIED","Source changed");};
    const request=sourceRequest(controller,check,()=>{},async session=>{owner=await workspace?.scope(session);});
    let deadline=performance.now()+8;
    const checkpoint=()=>{check();if(performance.now()<deadline)return;
      return (globalThis.scheduler?.yield?.()??new Promise(r=>setTimeout(r,0))).then(()=>{deadline=performance.now()+8;check();});};
    try{
      const data=await readBranch(id,controller,request,check,()=>{},false,checkpoint,true);
      check();verifyVisible(data);
      const value=await ReaderSourceFile.fingerprint(data,owner,prefixAt,check);
      if(ReaderPageIndex.sample(true)!==version)return null;
      probeCache={path,version,prefixAt,at:Date.now(),value};return value;
    }catch{return null;}finally{if(probeController===controller)probeController=null;controller.abort();}
  }
  ReaderSourceControl({pathId,capture:save,probe:probeCurrent,cancel:()=>{probeController?.abort();cancelCapture?.();}});
})();
