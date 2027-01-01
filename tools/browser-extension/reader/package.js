/* global ReaderSHA256 */
globalThis.ReaderArchive = (() => {
  const enc=new TextEncoder(), CHUNK=262144, id=s=>typeof s==="string"&&/^[\w-]{1,128}$/.test(s);
  const hex=a=>Array.from(a,x=>x.toString(16).padStart(2,"0")).join("");
  async function nextRoot(previous,bytes) {
    const joined=new Uint8Array(32+bytes.length);joined.set(previous);joined.set(bytes,32);
    return new Uint8Array(await crypto.subtle.digest("SHA-256",joined));
  }
  async function assetRoot(file) {
    let digest=new Uint8Array(32);
    for(let p=0;p<file.size;p+=CHUNK)digest=await nextRoot(digest,new Uint8Array(await file.slice(p,p+CHUNK).arrayBuffer()));
    return hex(digest);
  }
  // Buffer only a disk-write unit. A 50,000-message thread does not need 200,000 tiny OPFS writes.
  function buffered(w) {
    const parts=[];let size=0;
    async function flush(){if(size){await w.write(new Blob(parts));parts.length=0;size=0;}}
    return {async write(bytes){if(size+bytes.length>CHUNK)await flush();parts.push(bytes);size+=bytes.length;if(size>=CHUNK)await flush();},
      async close(){await flush();await w.close();},abort:()=>w.abort()};
  }
  // Stored members only. Never narrow offsets, sizes or counts before deciding
  // which ZIP64 fields are needed. CRC and source digest share the same read.
  const MAX32=0xffffffff;
  const crcTable=Uint32Array.from({length:256},(_,n)=>{
    for(let i=0;i<8;i++)n=n&1?0xedb88320^(n>>>1):n>>>1;
    return n>>>0;
  });
  function record(length,signature){
    const bytes=new Uint8Array(length), view=new DataView(bytes.buffer);
    view.setUint32(0,signature,true);
    return {bytes,u16:(p,n)=>view.setUint16(p,n,true),u32:(p,n)=>view.setUint32(p,n,true),
      u64:(p,n)=>view.setBigUint64(p,BigInt(n),true)};
  }
  function zipHeader({name,size,at,crc},central){
    const extra=[];
    if(size>=MAX32)extra.push(size,size);
    if(central&&at>=MAX32)extra.push(at);
    const n=central?46:30,x=extra.length?4+8*extra.length:0,p=central?6:4;
    const {bytes,u16,u32,u64}=record(n+name.length+x,central?0x02014b50:0x04034b50);
    u16(p,extra.length?45:20);u16(p+2,0x808);u16(p+8,0x2821); // UTF8, descriptor, 2000-01-01
    if(central){u16(4,45);u32(p+10,crc);u32(42,Math.min(at,MAX32));}
    u32(p+14,Math.min(size,MAX32));u32(p+18,Math.min(size,MAX32));
    u16(p+22,name.length);u16(p+24,x);bytes.set(name,n);
    if(x){const q=n+name.length;u16(q,1);u16(q+2,x-4);extra.forEach((v,i)=>u64(q+4+i*8,v));}
    return bytes;
  }
  function trailer(count,start,length){
    const wide=count>=65535||start>=MAX32||length>=MAX32;
    const tail=record(22,0x06054b50);
    tail.u16(8,Math.min(count,65535));tail.u16(10,Math.min(count,65535));
    tail.u32(12,Math.min(length,MAX32));tail.u32(16,Math.min(start,MAX32));
    if(!wide)return [tail.bytes];
    const end=record(56,0x06064b50),locator=record(20,0x07064b50);
    end.u64(4,44);end.u16(12,45);end.u16(14,45);end.u64(24,count);end.u64(32,count);
    end.u64(40,length);end.u64(48,start);locator.u64(8,start+length);locator.u32(16,1);
    return [end.bytes,locator.bytes,tail.bytes];
  }
  // OPFS cannot free a prefix of a file as it is copied into the upload ZIP.
  // Keep scratch segments aligned to the digest chain's 256 KiB units. This
  // bounds duplicate storage even when the only member is several GiB.
  const SEGMENT=32*CHUNK;
  async function* slices(file,check){
    for(let p=0;p<file.size;p+=CHUNK){
      check();
      yield new Uint8Array(await file.slice(p,p+CHUNK).arrayBuffer());
    }
  }
  function scratch(dir,name,owned) {
    const parts=[];
    let size=0,active,started=false,closed=false;
    async function seal(){
      if(active){await active.stream.close();active=null;}
    }
    async function remove(part){
      if(part.removed)return;
      await dir.removeEntry?.(part.name);
      part.removed=true;
    }
    async function abort(){
      if(active)await active.stream.abort().catch(()=>{});
      active=null;closed=true;
      for(const part of parts)await remove(part);
    }
    async function read(part){
      if(!closed||part.removed)throw Error("archive-format");
      const file=await part.handle.getFile();
      if(file.size!==part.size)throw Error("archive-format");
      return file;
    }
    const handle={
      async createWritable(){
        if(started)throw Error("archive-format");
        started=true;
        return {
          async write(data){
            if(closed)throw Error("archive-format");
            const length=data.size??data.byteLength;
            if(!Number.isSafeInteger(length)||length<0)throw Error("archive-format");
            for(let p=0;p<length;){
              if(!active){
                const key=parts.length?name+"."+parts.length:name;
                const file=await dir.getFileHandle(key,{create:true});
                const part={name:key,handle:file,size:0};
                parts.push(part);
                active={part,stream:await file.createWritable()};
              }
              const n=Math.min(length-p,SEGMENT-active.part.size);
              const piece=p===0&&n===length?data:data.subarray?data.subarray(p,p+n):data.slice(p,p+n);
              await active.stream.write(piece);
              active.part.size+=n;size+=n;p+=n;
              if(active.part.size===SEGMENT)await seal();
            }
          },
          async close(){await seal();closed=true;},
          abort
        };
      },
      // Only static card previews need a Blob before final packaging.
      async getFile(){
        const blobs=[];
        for(const part of parts){
          const file=await read(part);
          blobs.push(file.encrypted?new Blob([await file.arrayBuffer()]):file);
        }
        return blobs.length===1?blobs[0]:new Blob(blobs);
      }
    };
    owned.set(handle,{
      get size(){if(!closed)throw Error("archive-format");return size;},
      async *consume(check){
        for(const part of parts){
          // Release each owned segment BEFORE writing those same bytes into
          // the ZIP. Keep at most one segment of 256 KiB reads, never a whole
          // attachment or an extra on-disk copy of the current segment.
          const batch=[];
          for await(const bytes of slices(await read(part),check))batch.push(bytes);
          await remove(part);
          yield* batch;
        }
      }
    });
    return handle;
  }
  async function writer(dir,meta) {
    if(!id(meta.id)||!["tree","list"].includes(meta.lineage))throw Error("Invalid conversation identity");
    const title=String(meta.title||"ChatGPT").replace(/[\r\n]/g," ").slice(0,512)||"ChatGPT";
    const owned=new WeakMap();
    let assetIndex=0;
    const stage=()=>scratch(dir,"asset-"+(++assetIndex),owned);
    const bodyFile=scratch(dir,"body.tmp",owned),indexFile=scratch(dir,"index.tmp",owned);
    const body=buffered(await bodyFile.createWritable()),index=buffered(await indexFile.createWritable());
    const header=enc.encode(`# ${title}\n\n`),newline=enc.encode("\n\n");
    let position=header.length,prev=null,count=0,row,hash,bytes;await body.write(header);
    async function begin(r) {
      if(row||!id(r.id)||!["user","assistant"].includes(r.role)||!Array.isArray(r.assets))throw Error("Invalid source message");
      if(meta.lineage==="tree"&&(!Array.isArray(r.sourcePath)||!r.sourcePath.length||!r.sourcePath.every(id)))throw Error("Missing selected tree path");
      const label=enc.encode(`## ${r.role==="user"?"User":"Assistant"}\n\n`);await body.write(label);position+=label.length;
      row=r;bytes=0;hash=new ReaderSHA256();
    }
    async function text(value) {
      if(!row||typeof value!=="string")throw Error("No open source message");
      const part=enc.encode(value);hash.update(part);bytes+=part.length;await body.write(part);
    }
    async function end(){
      if(!row||!bytes)throw Error("Empty source message");
      const item={id:row.id,parent:meta.lineage==="tree"?prev:null,source_path:meta.lineage==="tree"?row.sourcePath:[],role:row.role,
        offset:position,bytes,sha256:hash.hex(),assets:row.assets,at:row.at||null};
      if(meta.excerpt&&row.question)item.question=row.question;
      await index.write(enc.encode(JSON.stringify(item)+"\n"));await body.write(newline);
      position+=bytes+2;prev=row.id;row=hash=null;count++;
    }
    async function finish(assets,report=()=>{},check=()=>{}){
      check();
      if(row||!count)throw Error("Incomplete message stream");
      await body.close();await index.close();
      const output=await dir.getFileHandle("import.zip",{create:true}),out=buffered(await output.createWritable());
      let written=0;const archiveHash=new ReaderSHA256(),directory=[];
      async function emit(part){
        written+=part.length;if(!Number.isSafeInteger(written))throw Error("archive-format");
        for(let p=0;p<part.length;p+=CHUNK){
          check();
          await out.write(part.subarray(p,p+CHUNK));
        }
        archiveHash.update(part);
      }
      async function member(path,handle,computeRoot=false){
        // External handles (including caller-owned input files) are read only.
        const source=owned.get(handle)??await handle.getFile();
        const name=enc.encode(path),size=source.size,at=written;
        if(name.length>65535||!Number.isSafeInteger(size)||size<0)throw Error("archive-format");
        await emit(zipHeader({name,size,at},false));
        let digest=new Uint8Array(32),crc=MAX32;
        let received=0;
        for await(const part of owned.has(handle)?source.consume(check):slices(source,check)){
          check();
          if(part.length!==Math.min(size-received,CHUNK))throw Error("archive-format");
          if(computeRoot)digest=await nextRoot(digest,part);
          for(let i=0;i<part.length;i++)crc=crcTable[(crc^part[i])&255]^(crc>>>8);
          await emit(part);received+=part.length;report({stage:"package",done:written});
        }
        if(received!==size)throw Error("archive-format");
        crc=(crc^MAX32)>>>0;
        const wide=size>=MAX32,d=record(wide?24:16,0x08074b50);
        d.u32(4,crc);
        if(wide){d.u64(8,size);d.u64(16,size);}else{d.u32(8,size);d.u32(12,size);}
        await emit(d.bytes);directory.push({name,size,at,crc});return hex(digest);
      }
      try{
        const manifest={version:"reader-chat-v1",source_id:meta.id,title,lineage:meta.lineage,messages:[],assets:[],partial:!!meta.partial};
        const images=new Set(meta.images);
        for(const [path,handle] of assets)manifest.assets.push({path,kind:images.has(path)?"image":"file",root:await member(path,handle,true)});
        await member("conversation.md",bodyFile);await member("reader/source.jsonl",indexFile);
        await member("manifest.json",{getFile:()=>new Blob([JSON.stringify(manifest)])});
        const start=written;
        for(const entry of directory)await emit(zipHeader(entry,true));
        for(const part of trailer(directory.length,start,written-start))await emit(part);
        check();await out.close();report({stage:"package",done:written});
        meta.zipDigest=archiveHash.hex();
        return output.getFile();
      }catch(e){await out.abort().catch(()=>{});throw e;}
    }
    return {begin,text,end,stage,finish,abort:()=>Promise.allSettled([body.abort(),index.abort()])};
  }
  async function build(dir,meta,readRows,assets,report){
    const archive=await writer(dir,meta);
    try{for await(const row of readRows()){
      await archive.begin(row);await archive.text(row.body);await archive.end();
    }return await archive.finish(assets,report);}
    catch(e){await archive.abort();throw e;}
  }
  return {writer,build,assetRoot,CHUNK};
})();
