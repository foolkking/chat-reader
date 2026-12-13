// Index a browser-backed Blob using UTF-8 byte ranges. Only the selected node/page item is decoded.
globalThis.ReaderSourceFile = (() => {
  const decoder = new TextDecoder("utf-8", {fatal:true});
  const ws = b => b===32 || b===13 || b===10 || b===9;
  function invalid(code="SOURCE_FORMAT_INVALID",message="Unrecognized conversation source.") { throw Object.assign(Error(message),{code}); }
  const branchFailure=()=>invalid("SOURCE_BRANCH_UNVERIFIED","The displayed branch could not be confirmed.");
  function decode(bytes){try{return JSON.parse(decoder.decode(bytes));}catch{invalid();}}
  function fileReader(file,cache={start:-1,window:new Uint8Array()}) {
    return async (a,b) => {
      if (!(a >= 0 && b >= a && b <= file.size)) invalid();
      // A large record is decoded once but never retained as a parser cache.
      // Paginated sources share one small window instead of one per page.
      if(b-a>262144)return decode(await file.slice(a,b).arrayBuffer());
      if (cache.file!==file || a < cache.start || b > cache.start + cache.window.length) {
        const window=new Uint8Array(await file.slice(a,a+262144).arrayBuffer());
        Object.assign(cache,{file,start:a,window});
      }
      return decode(cache.window.subarray(a-cache.start,b-cache.start));
    };
  }
  // Yield object fields or array items. Delimiters in escaped strings or nested containers never split a value.
  async function* entries(file, begin, end, object, check = ()=>{}, checkpoint) {
    const get=fileReader(file), open=object?123:91, close=object?125:93;
    let pos=begin,state="open",a=0,key=null,quoted=false,escape=false,bom=0;
    const stack=[];
    const stream=file.slice(begin,end).stream().getReader();
    try {
      for (;;) {
        check();const {done,value}=await stream.read();if(done)break;
        for(let i=0;i<value.length;i++,pos++) {
          if(checkpoint && (i & 16383)===0){
            const pause=checkpoint(pos-begin,end-begin);if(pause)await pause;
          }
          const b=value[i];
          if(bom){if(b!==(bom===1?187:191))invalid();bom=bom===1?2:0;continue;}
          if(begin===0&&pos===0&&b===239){bom=1;continue;}
          if(quoted) {
            if(escape)escape=false;
            else if(b===92)escape=true;
            else if(b===34) {
              quoted=false;
              if(state==="key"){key=await get(a,pos+1);state="colon";}
            }
            continue;
          }
          if(state==="value" && !stack.length && (b===44||b===close)) {
            if(pos===a)invalid();
            yield {key,start:a,end:pos};
            key=null;state=b===close?"done":"next";continue;
          }
          if(state==="value"){
            if(b===34)quoted=true;
            else if(b===123||b===91)stack.push(b===123?125:93);
            else if((b===125||b===93)&&stack.pop()!==b)invalid();
            continue;
          }
          if(ws(b))continue;
          if(state==="open"&&b===open){state="first";continue;}
          if(state==="first"&&b===close){state="done";continue;}
          if(state==="first"||state==="next"){
            if(object){if(b!==34)invalid();a=pos;state="key";quoted=true;continue;}
            state="start";
          }
          if(state==="colon"&&b===58){state="start";continue;}
          if(state!=="start"||[44,93,125,58].includes(b))invalid();
          a=pos;state="value";if(b===34)quoted=true;
          if(b===123||b===91)stack.push(b===123?125:93);
        }
      }
      if(state!=="done")invalid();
    }finally{await stream.cancel().catch(()=>{});stream.releaseLock();}
  }
  async function header(file,check,projectNames=false,checkpoint) {
    const fields=new Map(),get=fileReader(file);
    const wanted=new Set(["id","conversation_id","project_id","title","update_time","mapping","messages","current_node","page_info"]);
    if(projectNames){wanted.add("project_name");wanted.add("project_title");}
    for await(const f of entries(file,0,file.size,true,check,checkpoint)) {
      if(!wanted.has(f.key))continue;
      if(fields.has(f.key))invalid();
      if((f.key==="project_name"||f.key==="project_title")&&f.end-f.start>8192){fields.set(f.key,null);continue;}
      fields.set(f.key,["mapping","messages"].includes(f.key)?f:await get(f.start,f.end));
    }
    return Object.fromEntries(fields);
  }
  const valid=id=>typeof id==="string"&&/^[\w-]{1,128}$/.test(id);
  async function navigationEntry(ref,raw,warnings,cost){
    if(ref.hint!==undefined)return ref.hint;
    cost.conversions++;
    const result=FastTextExporter.records([await raw()],{allowEmpty:true});
    if(result.warnings.length)warnings.push(true);
    const m=result.messages[0];if(!m)return null;
    const title=m.role==="user"?(ReaderVisible(m,FastTextExporter).body||"").slice(0,1024).replace(/\s+/g," ").trim().slice(0,220):"";
    return {id:m.id,role:m.role,title:Array.from(title).join(""),hasFiles:!!(m.images?.length||m.attachments?.length||m.tables?.length)};
  }
  async function tree(file,h,leaf,check,report,checkpoint,navigation=false) {
    const range=h.mapping;if(!range)invalid();
    const nodes=new Map(),get=fileReader(file);let candidate,ambiguous=false;
    for await(const f of entries(file,range.start,range.end,true,check,checkpoint)) {
      if(!valid(f.key)||nodes.has(f.key))invalid();
      const n=await get(f.start,f.end);
      if(!n || n.parent!=null&&!valid(n.parent) || n.children!=null&&(!Array.isArray(n.children)||!n.children.every(valid)))invalid();
      nodes.set(f.key,{parent:n.parent,children:n.children||[],message:n.message?.id,hasMessage:n.message!=null,from:f.start,to:f.end,
        hint:navigation?FastTextExporter.navigationHint(n.message):undefined});
      if(leaf&&n.message?.id===leaf){if(candidate)ambiguous=true;candidate=f.key;}
      if(nodes.size%64===0)report({stage:"index",done:nodes.size});
    }
    report({stage:"index",done:nodes.size});
    check();if(!nodes.has(leaf)&&ambiguous)branchFailure();
    const selected=nodes.has(leaf)?leaf:candidate;
    if(leaf&&!selected)branchFailure();
    let last=selected||h.current_node;
    if(selected&&h.current_node) {
      const seen=new Set();
      for(let id=h.current_node;id;id=nodes.get(id)?.parent){
        if(seen.has(id))branchFailure();seen.add(id);
        if(id===selected){last=h.current_node;break;}
      }
    }
    const seen=new Set();
    while(nodes.get(last)?.children.length) {
      const children=nodes.get(last).children;
      if(children.length!==1||seen.has(last))branchFailure();
      seen.add(last);last=children[0];
    }
    if(!nodes.has(last))branchFailure();
    seen.clear();const branch=[],ids=new Set();
    for(let id=last;id!=null;id=nodes.get(id).parent) {
      if(seen.has(id)||!nodes.has(id))branchFailure();seen.add(id);branch.push(id);
      if(nodes.get(id).message){if(ids.has(nodes.get(id).message))branchFailure();ids.add(nodes.get(id).message);}
    }
    if(selected&&!seen.has(selected))branchFailure();
    if(navigation)for(const key of nodes.keys())if(!seen.has(key))nodes.delete(key);
    branch.reverse();const warnings=[],cost={conversions:0},byMessage=new Map(branch.filter(k=>nodes.get(k).message).map(k=>[nodes.get(k).message,k]));
    async function rawMessage(id){
      check();const n=nodes.get(byMessage.get(id));return n?(await get(n.from,n.to)).message:null;
    }
    async function* indexRows(){
      let count=0;
      for(const key of branch){
        const pause=checkpoint?.();if(pause)await pause;
        check();const n=nodes.get(key);if(!n.hasMessage)continue;
        const entry=await navigationEntry(n,async()=>(await get(n.from,n.to)).message,warnings,cost);
        if(entry){if(!valid(entry.id))invalid();count++;yield {...entry,sourcePath:[key]};}
      }
      if(!count)invalid();
    }
    async function row(id){
      check();const key=byMessage.get(id);if(!key)return null;
      const n=nodes.get(key),raw=await get(n.from,n.to);
      return FastTextExporter.records([raw.message],{allowEmpty:true}).messages.find(m=>m.id===id)||null;
    }
    async function* rows() {
      let segment=[];const displayed=new Set();
      for(const key of branch){
        check();segment.push(key);
        const n=nodes.get(key);if(!n.hasMessage)continue;
        const raw=await get(n.from,n.to);
        const result=FastTextExporter.records([raw.message],{allowEmpty:true});
        for(let i=0;i<result.warnings.length;i++)warnings.push(i<(result.imageWarnings||0)?"image":true);
        for(const row of result.messages){
          if(!valid(row.id)||displayed.has(row.id))invalid();
          displayed.add(row.id);row.sourcePath=segment;segment=[];yield row;
        }
      }
      if(!displayed.size)invalid();
    }
    // DOM attributes can name mapping nodes rather than message IDs. Expose
    // only aliases on the validated branch; keep row IDs and wire paths intact.
    const identities=new Set([...branch,...ids]);
    return {title:h.title||"ChatGPT",branch:last,source:"conversation-tree",ids,identities,rows,row,warnings,indexRows,rawMessage,cost,
      sourceEdge:id=>{const key=byMessage.get(id);return [key,nodes.get(key)?.parent??null];},
      messageOrder:()=>new Map([...byMessage].flatMap(([id,key],i)=>[[id,i],[key,i]]))};
  }
  // The fork owns source selection and requests. These callbacks only consume each authorized response.
  function conversation(id,leaf,check,report=()=>{},checkpoint,navigation=false) {
    const keys=new Map(),cache={start:-1,window:new Uint8Array()};let title;
    async function read(response,page) {
      const file=await response.readerFile(page);
      report({stage:"index"});
      const headerCheckpoint=checkpoint&&((done,total)=>checkpoint(done,total,page));
      const h=await header(file,check,false,headerCheckpoint);
      if(h.conversation_id!=null&&h.conversation_id!==id)branchFailure();
      return {file,h};
    }
    return {
      async tree(response){const {file,h}=await read(response,1);return tree(file,h,leaf,check,report,checkpoint,navigation);},
      async page(response,number){
        const {file,h}=await read(response,number);
        if(h.mapping&&number===1)return {result:await tree(file,h,leaf,check,report,checkpoint,navigation)};
        if(!h.messages||typeof h.page_info?.has_previous_page!=="boolean")invalid("SOURCE_PAGE_INVALID");
        title||=h.title||"ChatGPT";
        const get=fileReader(file,cache);let ordinal=0;
        for await(const f of entries(file,h.messages.start,h.messages.end,false,check,checkpoint)){
          const value=await get(f.start,f.end),m=value?.message??value;if(!valid(m?.id))invalid("SOURCE_PAGE_INVALID");
          const row={get,from:f.start,to:f.end,time:m.create_time,id:m.id,page:number,ordinal:ordinal++,
            hint:navigation?FastTextExporter.navigationHint(m):undefined};
          if(keys.has(m.id)){
            const old=keys.get(m.id),previous=await old.get(old.from,old.to);
            if(!FastTextExporter.samePageRecord(previous,value))invalid("SOURCE_PAGE_CHANGED","Conversation changed between pages.");
            // Equivalent to prepending each older page and keeping its first occurrence.
            if(number>old.page)keys.set(m.id,row);
          }else {keys.set(m.id,row);
            if(keys.size%64===0)report({stage:"index",done:keys.size});}
        }
        report({stage:"index",done:keys.size});
        if(h.page_info.has_previous_page)return {before:h.page_info.start_cursor};
        const descriptors=[...keys.values()].sort((a,b)=>b.page-a.page||a.ordinal-b.ordinal);
        if(descriptors.every(m=>Number.isFinite(m.time)))descriptors.sort((a,b)=>a.time-b.time);
        const warnings=[],cost={conversions:0};
        async function rawMessage(id){check();const m=keys.get(id);if(!m)return null;
          const value=await m.get(m.from,m.to);return value.message??value;}
        async function* indexRows(){
          let count=0;
          for(const m of descriptors){const pause=checkpoint?.();if(pause)await pause;
            check();const entry=await navigationEntry(m,()=>rawMessage(m.id),warnings,cost);
            if(entry){count++;yield entry;}}
          if(!count)invalid();
        }
        async function* rows() {
          let displayed=false;for(const m of descriptors){check();const value=await m.get(m.from,m.to);
            const r=FastTextExporter.records([value.message??value],{allowEmpty:true});
            for(let i=0;i<r.warnings.length;i++)warnings.push(i<(r.imageWarnings||0)?"image":true);
            if(r.messages.length)displayed=true;yield* r.messages;}
          if(!displayed)invalid();
        }
        async function row(id){check();const m=keys.get(id);if(!m)return null;
          const value=await m.get(m.from,m.to);return FastTextExporter.records([value.message??value],{allowEmpty:true}).messages.find(r=>r.id===id)||null;}
        return {result:{source:"paginated-conversation",title,ids:new Set(keys.keys()),rows,row,warnings,indexRows,rawMessage,cost,
          messageOrder:()=>new Map(descriptors.map((m,i)=>[m.id,i]))}};
      }
    };
  }
  async function fingerprint(data,scope,prefixAt=0,check=()=>{}){
    if(data.source!=="conversation-tree"||!data.sourceEdge||!data.rawMessage||!/^[a-f0-9]{64}$/.test(scope||""))return null;
    const hash=async value=>Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",new TextEncoder().encode(value))),b=>b.toString(16).padStart(2,"0")).join("");
    // Match the pagination adapter's two documented non-semantic fields only.
    // Unknown metadata, visibility, tool content and branch edges remain evidence.
    function stable(v,level=0){
      if(!v||typeof v!=="object")return v;
      if(Array.isArray(v))return v.map(x=>stable(x));
      const out={};for(const k of Object.keys(v).sort()){
        if(level===1&&k==="update_time"&&(v[k]==null||Number.isFinite(v[k]))||level===2&&k==="request_id"&&(v[k]==null||typeof v[k]==="string"))continue;
        const value=stable(v[k],level===1&&k==="metadata"?2:0);
        if(level===1&&k==="metadata"&&(value==null||typeof value==="object"&&!Array.isArray(value)&&!Object.keys(value).length))continue;
        Object.defineProperty(out,k,{value,enumerable:true});
      }return out;
    }
    const order=data.messageOrder();let digest=await hash("Reader raw source v1\0"+scope),prefix=null,count=0,deadline=performance.now()+8;
    for(const id of [...data.ids].sort((a,b)=>order.get(a)-order.get(b))){
      check();const raw=await data.rawMessage(id);if(!raw)return null;
      digest=await hash(digest+JSON.stringify([data.sourceEdge(id),stable(raw,1)]));count++;
      if(count===prefixAt)prefix=digest;
      if(performance.now()>deadline){await (globalThis.scheduler?.yield?.()??new Promise(r=>setTimeout(r,0)));deadline=performance.now()+8;}
    }
    check();return {version:1,scope,count,digest,prefix};
  }
  return {entries,header,tree,conversation,fileReader,fingerprint};
})();
