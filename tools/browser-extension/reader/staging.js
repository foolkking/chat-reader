// Only extension documents load this module. A user-chosen directory is scoped
// to a paired device. Existing transfers keep their original location and key.
globalThis.ReaderStaging=(()=>{
  const BLOCK=262144,OVERHEAD=12+16,FRAME=BLOCK+OVERHEAD,enc=new TextEncoder();
  const valid=/^(?:reader-catalogue-)?[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i;
  const member=/^(?:(?:asset-[1-9]\d*|body\.tmp|index\.tmp)(?:\.[1-9]\d*)?|import\.zip|catalogue\.json|project-names\.json)$/;
  const unavailable=()=>Object.assign(Error("staging-folder"),{code:"STAGING_FOLDER_UNAVAILABLE"});
  let opening;
  // Store handles, non-exportable keys and task names only. IndexedDB follows
  // the current split profile, unlike chrome.storage.local and .session.
  function database(){
    if(!opening)opening=new Promise((resolve,reject)=>{
      const req=indexedDB.open("reader-staging",1);
      req.onupgradeneeded=()=>req.result.createObjectStore("handles");
      req.onerror=()=>reject(req.error);
      req.onsuccess=()=>{
        const db=req.result;
        db.onclose=()=>{opening=null;};
        db.onversionchange=()=>{db.close();opening=null;};
        resolve(db);
      };
    }).catch(e=>{opening=null;throw e;});
    return opening;
  }
  async function record(op,...args){
    const db=await database();
    return new Promise((resolve,reject)=>{
      const t=db.transaction("handles",op==="get"||op==="getAllKeys"?"readonly":"readwrite");
      const request=t.objectStore("handles")[op](...args);
      t.oncomplete=()=>resolve(request.result);
      t.onabort=()=>reject(t.error||unavailable());
    });
  }
  // A failed build can outlive its directory permission. Keep its cleanup
  // handle under an unrelated key so a late cleanup cannot erase a retry.
  // Both names change in one transaction, or neither does.
  async function detach(name,state,retain){
    const db=await database();
    return new Promise((resolve,reject)=>{
      const tx=db.transaction("handles","readwrite"),store=tx.objectStore("handles");
      const read=store.get(name),leftover=retain?crypto.randomUUID():null;
      read.onsuccess=()=>{
        if(read.result?.prefix!==state.prefix){tx.abort();return;}
        if(retain)store.add({...read.result,detached:true},leftover);
        store.delete(name);
      };
      tx.oncomplete=()=>resolve(leftover);
      tx.onabort=()=>reject(tx.error||unavailable());
    });
  }
  function folderError(e){
    if(e.name==="NotAllowedError"||e.name==="SecurityError")throw unavailable();
    throw e;
  }
  async function permission(directory){
    if(await directory.queryPermission({mode:"readwrite"}).catch(()=>null)!=="granted")throw unavailable();
  }
  async function choose(device,folder){
    if(!device)throw unavailable();
    if(!folder)return record("delete","choice:"+device);
    await permission(folder);
    await record("put",folder,"choice:"+device);
    // Regranting the old folder is a chance to release interrupted builds
    // even if the offscreen document stays open. Never touch a live binding.
    for(const name of await record("getAllKeys")){
      if(!valid.test(name))continue;
      const state=await record("get",name);
      if(state?.detached&&state.device===device&&await folder.isSameEntry(state.parent).catch(()=>false))
        await remove(name,state).catch(()=>{});
    }
  }
  const chosen=device=>device?record("get","choice:"+device):null;
  async function forgetDetached(getCurrent){
    const keys=await record("getAllKeys"),current=await getCurrent();
    for(const name of keys){
      if(name.startsWith("choice:")&&name!=="choice:"+current)await record("delete",name);
    }
  }
  function params(iv,name,index,final){
    return {name:"AES-GCM",iv,additionalData:enc.encode(`${name}/${index}/${Number(final)}`)};
  }
  // Every full block is followed by another block. An authenticated short
  // final block (possibly empty) prevents a cut at a frame boundary looking
  // like a complete file. Plaintext stays in the extension's working buffers.
  async function writable(handle,key,name){
    const stream=await handle.createWritable().catch(folderError);
    let buf=new Uint8Array(BLOCK),used=0,index=0;
    async function flush(final){
      const iv=crypto.getRandomValues(new Uint8Array(12));
      const cipher=await crypto.subtle.encrypt(params(iv,name,index++,final),key,buf.subarray(0,used));
      await stream.write(new Blob([iv,cipher])).catch(folderError);used=0;
    }
    return {
      async write(value){
        const bytes=value instanceof Uint8Array?value:new Uint8Array(value instanceof Blob?await value.arrayBuffer():value);
        for(let p=0;p<bytes.length;){
          const n=Math.min(BLOCK-used,bytes.length-p);
          buf.set(bytes.subarray(p,p+n),used);used+=n;p+=n;
          if(used===BLOCK)await flush(false);
        }
      },
      async close(){await flush(true);await stream.close().catch(folderError);buf=null;},
      async abort(){buf=null;await stream.abort();}
    };
  }
  async function readable(file,key,name){
    const last=Math.floor(file.size/FRAME),tail=file.size%FRAME-OVERHEAD;
    if(tail<0)throw unavailable();
    async function block(i){
      const bytes=new Uint8Array(await file.slice(i*FRAME,(i+1)*FRAME).arrayBuffer().catch(folderError));
      const raw=await crypto.subtle.decrypt(params(bytes.subarray(0,12),name,i,i===last),key,bytes.subarray(12));
      return new Uint8Array(raw);
    }
    const end=last*BLOCK+tail;
    // Verify the terminator even when the reader has no final payload to read.
    if(!tail)await block(last);
    function view(start,stop){
      const size=stop-start;
      async function part(pos){
        const bytes=await block(Math.floor(pos/BLOCK)),offset=pos%BLOCK;
        return bytes.subarray(offset,offset+stop-pos);
      }
      return {size,encrypted:true,
        slice(a=0,b=size){
          const clamp=p=>Math.min(size,Math.max(0,p<0?size+p:p));
          return view(start+clamp(a),start+Math.max(clamp(a),clamp(b)));
        },
        async arrayBuffer(){
          const bytes=new Uint8Array(size);
          for(let p=start;p<stop;){const v=await part(p);bytes.set(v,p-start);p+=v.length;}
          return bytes.buffer;
        },
        stream(){
          let p=start;
          return new ReadableStream({async pull(controller){
            if(p===stop){controller.close();return;}
            const bytes=await part(p);p+=bytes.length;controller.enqueue(bytes);
          }});
        }
      };
    }
    return view(0,end);
  }
  function directory({dir,key,prefix}){
    const path=name=>{if(!member.test(name))throw unavailable();return prefix+name+".bin";};
    return {kind:"directory",checkAccess:()=>permission(dir),
      async getFileHandle(name,opts){
        const h=await dir.getFileHandle(path(name),opts).catch(folderError);
        return {name,kind:"file",createWritable:()=>writable(h,key,name),
          getFile:async()=>readable(await h.getFile().catch(folderError),key,name)};
      },
      removeEntry:name=>dir.removeEntry(path(name)).catch(folderError),
      async *[Symbol.asyncIterator](){
        try{
          for await(const [n,h] of dir){
            if(!n.startsWith(prefix)||!n.endsWith(".bin")||h.kind!=="file")continue;
            const name=n.slice(prefix.length,-4);
            if(member.test(name))yield [name,{kind:"file"}];
          }
        }catch(e){folderError(e);}
      }
    };
  }
  async function createExternal(name,device,parent){
    await permission(parent);
    const key=await crypto.subtle.generateKey({name:"AES-GCM",length:256},false,["encrypt","decrypt"]);
    const folder="ChatReader-"+crypto.randomUUID();
    try{await parent.getDirectoryHandle(folder);throw unavailable();}
    catch(e){if(e.name!=="NotFoundError")throw e;}
    const dir=await parent.getDirectoryHandle(folder,{create:true});
    const state={device,parent,folder,dir,key,prefix:crypto.randomUUID()+"-"};
    try{await record("add",state,name);}
    catch(e){await parent.removeEntry(folder).catch(()=>{});throw e;}
    return directory(state);
  }
  async function remove(name,state){
    const {parent,folder,dir}=state;
    await permission(parent);
    const current=await parent.getDirectoryHandle(folder).catch(e=>{if(e.name!=="NotFoundError")throw e;});
    if(!current||!await current.isSameEntry(dir)){
      // A disconnected disk or a moved folder can make the old name disappear.
      // Retain the handle unless the directory itself is also confirmed gone.
      try{await dir[Symbol.asyncIterator]().next();throw unavailable();}
      catch(e){if(e.name!=="NotFoundError")throw e;}
      return detach(name,state,false);
    }
    const own=directory(state);
    for await(const [n] of own)await own.removeEntry(n);
    // A foreign file must survive even if it appeared during cleanup.
    try{await parent.removeEntry(folder);}
    catch(e){if(e.name!=="InvalidModificationError"&&e.name!=="NotFoundError")throw e;}
    await detach(name,state,false);
  }
  async function root(){
    // A chosen folder does not need a writable OPFS root to open.
    const browser=()=>navigator.storage.getDirectory();
    return {
      async getDirectoryHandle(name,{create=false,device,fresh=false}={}){
        if(!valid.test(name))return (await browser()).getDirectoryHandle(name,{create});
        const state=await record("get",name);
        if(state&&(!device||device!==state.device))throw unavailable();
        // Only an authorized, unsealed recapture may choose new storage.
        // Reopening a sealed ZIP must always use its original handle and key.
        if(state&&!(create&&fresh)){
          await permission(state.dir);
          return directory(state);
        }
        const parent=create&&device&&await chosen(device);
        if(state){
          if(parent)await permission(parent);
          const old=await detach(name,state,true);
          await remove(old,state).catch(()=>{}); // Retry through the existing orphan sweep.
        }
        if(parent)return createExternal(name,device,parent).catch(folderError);
        return (await browser()).getDirectoryHandle(name,{create});
      },
      async removeEntry(name,opts){
        const state=valid.test(name)&&await record("get",name);
        if(state)return remove(name,state);
        return (await browser()).removeEntry(name,opts);
      },
      async *[Symbol.asyncIterator](){
        const base=await browser().catch(()=>null);
        if(base)yield* base;
        for(const name of await record("getAllKeys")){
          if(!valid.test(name))continue;
          const state=await record("get",name);
          if(state)yield [name,directory(state)];
        }
      }
    };
  }
  return {root,chosen,choose,forgetDetached};
})();
