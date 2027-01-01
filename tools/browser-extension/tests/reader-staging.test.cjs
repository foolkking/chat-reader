// Count pending writes as well as closed files. An atomic OPFS writable consumes
// space before its new file becomes visible to getFile().
const test = require("node:test"), assert = require("node:assert/strict");
const {createHash} = require("node:crypto");
const {openDiskFile, writeSparseTail} = require("./support/reader-disk-file.cjs");
globalThis.fflate = require("../reader/vendor/fflate-0.8.3.js");
globalThis.FastTextExporter = require("../extension/fast-text.js");
for (const name of ["progress","routes","sha256","source-file","package","upload","visible","zip-source","archive-source"])
  require("../reader/" + name + ".js");
const MiB = 1024 * 1024;
const sha = data => createHash("sha256").update(data).digest("hex");

function storage(limit = Infinity) {
  const files = new Map();
  const stats = {used:0, peak:0, maxRead:0, files, limit, removed:[]};
  return Object.assign(stats, {
    async removeEntry(name) {
      assert.ok(files.has(name), "only owned files may be removed");
      stats.used -= files.get(name).size;
      files.delete(name);
      stats.removed.push(name);
    },
    async getFileHandle(name, {create=false}={}) {
      if (create && !files.has(name)) files.set(name, new Blob());
      assert.ok(files.has(name));
      return {
        name,
        async getFile() {
          const file = files.get(name);
          const result = file.slice();
          result.slice = (start,end) => {
            assert.equal(files.get(name), file, "deleted or replaced source read");
            const part = file.slice(start,end);
            stats.maxRead = Math.max(stats.maxRead, part.size);
            return part;
          };
          return result;
        },
        async createWritable() {
          const parts = [];
          let pending = 0, closed = false;
          return {
            async write(data) {
              assert.ok(!closed);
              const part = new Blob([data]);
              if (stats.used + part.size > stats.limit)
                throw new DOMException("test OPFS capacity reached","QuotaExceededError");
              stats.used += part.size;
              stats.peak = Math.max(stats.peak,stats.used);
              pending += part.size;
              parts.push(part);
            },
            async close() {
              assert.ok(!closed);
              closed = true;
              stats.used -= files.get(name).size;
              files.set(name,new Blob(parts));
            },
            async abort() {
              if (!closed) stats.used -= pending;
              closed = true;
            }
          };
        }
      };
    }
  });
}

function fixture(lengths) {
  const attachments = lengths.map((size,i) => ({id:`file-${i}`,name:`样本-${i}.bin`,size}));
  const chat = {id:"sample",title:"Synthetic",current_node:"node",mapping:{
    node:{parent:null,children:[],message:{id:"msg",author:{role:"user"},
      content:{content_type:"text",parts:["Staging check"]},metadata:{attachments}}}
  }};
  const files = {"conversations.json":new TextEncoder().encode(JSON.stringify([chat]))};
  const hashes = attachments.map(({id,name,size},i) => {
    const data = Buffer.alloc(size, i+1);
    data[0] = 83;data[size-1] = 91;
    files[id+"-"+name] = data;
    return sha(data);
  });
  return {source:new Blob([fflate.zipSync(files,{level:0})]),hashes};
}

async function verify(result, hashes) {
  const bytes = new Uint8Array(await result.file.arrayBuffer());
  assert.equal(sha(bytes),result.sha256);
  assert.equal(result.partial,false);
  const members = fflate.unzipSync(bytes);
  const json = name => JSON.parse(Buffer.from(members[name]).toString());
  const assets = json("manifest.json").assets;
  assert.equal(assets.length,hashes.length);
  assert.deepEqual(json("reader/source.jsonl").assets,assets.map(x=>x.path));
  assert.match(Buffer.from(members["conversation.md"]).toString(),/Staging check/);
  for (const [i,entry] of assets.entries()) {
    assert.equal(sha(members[entry.path]),hashes[i]);
    assert.equal(await ReaderArchive.assetRoot(new Blob([members[entry.path]])),entry.root);
  }
}

for (const lengths of [[24*MiB+37],Array(12).fill(2*MiB+3)]) {
  test(`package ${lengths.length} attachment(s) under a shared 33 MiB budget`,async t=>{
    const {source,hashes}=fixture(lengths);
    const dir=storage(33*MiB);
    const catalogue=await ReaderLocalArchive.open(source,storage());
    const result=await catalogue.build("sample",dir);
    await verify(result,hashes);
    t.diagnostic(JSON.stringify({zip:result.file.size,sha256:result.sha256,peak:dir.peak,maxRead:dir.maxRead}));
    assert.ok(dir.maxRead>0 && dir.maxRead<=256*1024);
    assert.ok(dir.peak<=lengths.reduce((a,b)=>a+b)+8*MiB+64*1024);
    assert.equal(dir.used,result.file.size);
    assert.deepEqual([...dir.files.keys()],["import.zip"]);
  });
}

test("a pessimistic quota estimate cannot reject a valid ZIP before OPFS writes",async t=>{
  const before=Object.getOwnPropertyDescriptor(navigator,"storage");
  Object.defineProperty(navigator,"storage",{configurable:true,value:{estimate:async()=>({quota:MiB,usage:MiB})}});
  t.after(()=>{if(before)Object.defineProperty(navigator,"storage",before);else delete navigator.storage;});
  const {source,hashes}=fixture([1234]);
  const catalogue=await ReaderLocalArchive.open(source,storage(MiB));
  await verify(await catalogue.build("sample",storage(MiB)),hashes);
});

test("a package that fits exactly does not need a second copy of its current segment",async t=>{
  const {source,hashes}=fixture([24*MiB+19,3*MiB+7]);
  const catalogue=await ReaderLocalArchive.open(source,storage());
  const reference=await catalogue.build("sample",storage());
  const dir=storage(reference.file.size);
  const result=await catalogue.build("sample",dir);
  await verify(result,hashes);
  assert.equal(result.sha256,reference.sha256);
  assert.equal(dir.peak,result.file.size);
  assert.ok(dir.maxRead<=262144);
  t.diagnostic(JSON.stringify({zip:result.file.size,peak:dir.peak}));
});

test("a genuine quota failure aborts the staged member and the original can be retried",async()=>{
  const {source,hashes}=fixture([9*MiB+21]);
  const catalogue=await ReaderLocalArchive.open(source,storage());
  const dir=storage(8*MiB+1024);
  await assert.rejects(catalogue.build("sample",dir),{name:"QuotaExceededError"});
  assert.equal(dir.used,0);
  assert.equal(dir.files.has("import.zip"),false);
  assert.ok(dir.removed.includes("asset-1"));
  await verify(await catalogue.build("sample",storage()),hashes);
});

test("a cancelled package is never sealed and retry reads the unchanged external source",async()=>{
  const {source,hashes}=fixture([10*MiB+13]);
  const catalogue=await ReaderLocalArchive.open(source,storage());
  const dir=storage();let cancel=false;
  await assert.rejects(catalogue.build("sample",dir,{
    report(step){if(step.stage==="package"&&step.done>9*MiB)cancel=true;},
    check(){if(cancel)throw new DOMException("cancel","AbortError");}
  }),{name:"AbortError"});
  assert.ok(dir.removed.includes("asset-1"));
  assert.equal(dir.files.get("import.zip")?.size??0,0);
  await verify(await catalogue.build("sample",storage()),hashes);
});

test("capture keeps preview images readable until packaging and never removes borrowed handles",async()=>{
  const dir=storage(),meta={id:"direct",lineage:"list",images:["assets/picture.png"],excerpt:true};
  const writer=await ReaderArchive.writer(dir,meta);
  const discarded=await writer.stage().createWritable();
  await discarded.write(new Uint8Array(8*MiB+9));await discarded.abort();
  assert.equal(dir.used,0);
  const picture=writer.stage(),w=await picture.createWritable();
  const data=Buffer.alloc(9*MiB+203,5);
  for(let i=0;i<data.length;i+=196608)await w.write(data.subarray(i,i+196608));
  await w.close();
  const preview=await picture.getFile();
  assert.equal(preview.size,data.length);
  assert.deepEqual(Buffer.from(await preview.slice(8*MiB-3,8*MiB+7).arrayBuffer()),data.subarray(8*MiB-3,8*MiB+7));
  const borrowed=await dir.getFileHandle("user-selected.bin",{create:true});
  const original=await borrowed.createWritable();await original.write(data.subarray(0,11));await original.close();
  const assets=new Map([["assets/picture.png",picture],["assets/doc.bin",borrowed]]);
  await writer.begin({id:"m1",role:"user",assets:[...assets.keys()]});
  await writer.text("Staging check");await writer.end();
  const file=await writer.finish(assets);
  await verify({file,sha256:meta.zipDigest,partial:false},[sha(data),sha(data.subarray(0,11))]);
  assert.deepEqual([...dir.files.keys()],["user-selected.bin","import.zip"]);
  assert.equal((await borrowed.getFile()).size,11);
  assert.equal(sha(await (await dir.getFileHandle("import.zip")).getFile().then(f=>f.arrayBuffer()).then(b=>new Uint8Array(b))),meta.zipDigest);
});

// Use an independent, disposable filesystem for the chosen folder. Chrome's
// own structured cloning, private contexts and OPFS are tested by the browser
// gate. The shim here only maps opaque handle records to a Map in this process.
function folders(t) {
  const fs=require("node:fs"),os=require("node:os"),path=require("node:path"),vm=require("node:vm");
  const target=fs.mkdtempSync(path.join(os.tmpdir(),"reader-selected-folder-"));
  const state={allowed:true,records:new Map(),max:0};
  const base={async getDirectoryHandle(){return storage(1024);},async *[Symbol.asyncIterator](){}};
  const dirAt=dir=>({
    kind:"directory",name:path.basename(dir),path:dir,
    async queryPermission(){return state.allowed?"granted":"denied";},
    async isSameEntry(other){return other.path===dir;},
    async getDirectoryHandle(name,{create=false}={}){
      const p=path.join(dir,name);
      assert.equal(path.dirname(p),dir);
      if(create)fs.mkdirSync(p);
      if(!fs.existsSync(p))throw new DOMException("missing","NotFoundError");
      return dirAt(p);
    },
    async getFileHandle(name){
      const p=path.join(dir,name);
      assert.equal(path.dirname(p),dir);
      return {getFile:()=>openDiskFile(p,262144+28),async createWritable(){
        const f=await fs.promises.open(p,"w");
        return {async write(bytes){
          state.max=Math.max(state.max,bytes.size);
          await f.writeFile(new Uint8Array(await bytes.arrayBuffer()));
        },close:()=>f.close(),abort:()=>f.close()};
      }};
    },
    async *[Symbol.asyncIterator](){
      for(const e of fs.readdirSync(dir,{withFileTypes:true}))
        yield [e.name,{kind:e.isDirectory()?"directory":"file"}];
    },
    async removeEntry(n,opts){
      assert.ok(!opts?.recursive,"no recursive removal on an external filesystem");
      const p=path.join(dir,n);
      assert.equal(path.dirname(p),dir);
      if(!fs.statSync(p).isDirectory())return fs.unlinkSync(p);
      if(fs.readdirSync(p).length)throw new DOMException("not empty","InvalidModificationError");
      fs.rmdirSync(p);
    }
  });
  const idb={open(){
    const req={result:{transaction(){
      const tx={objectStore:()=>({
        get(n){
          const req={result:state.records.get(n)};
          queueMicrotask(()=>req.onsuccess?.());
          return req;
        },getAllKeys:()=>({result:[...state.records.keys()]}),
        add(v,n){assert.ok(!state.records.has(n));state.records.set(n,v);return {};},
        put(v,n){state.records.set(n,v);return {};},delete(n){state.records.delete(n);return {};}
      })};
      tx.abort=()=>{tx.aborted=true;};
      queueMicrotask(()=>queueMicrotask(()=>tx.aborted?tx.onabort():tx.oncomplete()));return tx;
    }}};
    queueMicrotask(()=>req.onsuccess());return req;
  }};
  const ctx=vm.createContext({crypto,Uint8Array,Blob,TextEncoder,ReadableStream,indexedDB:idb,navigator:{storage:{async getDirectory(){
    if(state.browserError)throw state.browserError;
    return base;
  }}}});
  vm.runInContext(fs.readFileSync(path.join(__dirname,"../reader/staging.js"),"utf8"),ctx);
  return {api:ctx.ReaderStaging,parent:dirAt(target),fs,path,state};
}

test("an unsealed retry switches storage and deferred cleanup cannot erase the new binding",async t=>{
  const {api,parent,state,fs}=folders(t),root=await api.root(),device="device",name=crypto.randomUUID();
  await api.choose(device,parent);
  const first=await root.getDirectoryHandle(name,{device,create:true});
  const previous=state.records.get(name);
  const writer=await (await first.getFileHandle("body.tmp",{create:true})).createWritable();
  await writer.write(new Uint8Array(12));await writer.close();
  state.allowed=false;
  await assert.rejects(root.removeEntry(name),{code:"STAGING_FOLDER_UNAVAILABLE"});
  await api.choose(device,null);
  await assert.rejects(root.getDirectoryHandle(name,{device:"wrong",create:true,fresh:true}),
    {code:"STAGING_FOLDER_UNAVAILABLE"});
  assert.equal(state.records.get(name),previous);
  const next=await root.getDirectoryHandle(name,{device,create:true,fresh:true});
  assert.equal(next.limit,1024);
  assert.ok(!state.records.has(name));
  const [retired]=state.records.keys();
  assert.notEqual(retired,name);
  assert.deepEqual({...state.records.get(retired)},{...previous,detached:true});
  state.allowed=true;
  const resolve=parent.getDirectoryHandle;
  parent.getDirectoryHandle=async()=>{throw new DOMException("temporarily disconnected","NotFoundError");};
  await api.choose(device,parent);
  parent.getDirectoryHandle=resolve;
  assert.equal(state.records.get(retired).prefix,previous.prefix);
  await root.getDirectoryHandle(name,{device,create:true,fresh:true});
  const current=state.records.get(name);
  assert.notEqual(current.prefix,previous.prefix);
  await api.choose(device,parent);
  assert.ok(!state.records.has(retired));
  assert.ok(!fs.existsSync(previous.dir.path));
  assert.equal(state.records.get(name),current);
  assert.ok(fs.existsSync(current.dir.path));
  await root.removeEntry(name);
  assert.deepEqual(fs.readdirSync(parent.path),[]);
});

test("a late device sweep keeps the current device's newly selected folder",async t=>{
  const {api,parent,state}=folders(t);
  await api.choose("first",parent);
  await api.choose("current",parent);
  await api.forgetDetached(async()=>"current");
  assert.equal(await api.chosen("current"),parent);
  assert.equal(await api.chosen("first"),undefined);
  assert.equal(state.records.size,1);
});

test("a full browser store can use an encrypted folder for catalogue, assets and ZIP without changing any archive bytes",async t=>{
  const {api,parent,fs,path,state}=folders(t),root=await api.root(),device="device",key=crypto.randomUUID();
  const catalogueKey="reader-catalogue-"+crypto.randomUUID();
  const {source,hashes}=fixture([9*MiB+37,262144,201]);
  const baseline=await ReaderLocalArchive.open(source,storage());
  const normal=await baseline.build("sample",storage());
  await assert.rejects(baseline.build("sample",await root.getDirectoryHandle(key,{create:true,device})),{name:"QuotaExceededError"});
  await api.choose(device,parent);
  state.browserError=new DOMException("OPFS cannot open","QuotaExceededError");
  await assert.rejects(root.getDirectoryHandle(crypto.randomUUID(),{create:true,device:"other"}),{name:"QuotaExceededError"});
  const cat=await root.getDirectoryHandle(catalogueKey,{create:true,device});
  const catalogue=await ReaderLocalArchive.open(source,cat);
  const dir=await root.getDirectoryHandle(key,{create:true,device});
  const result=await catalogue.build("sample",dir);
  assert.equal(result.file.encrypted,true);
  assert.equal(result.sha256,normal.sha256);
  const entries=[];
  for await(const [name] of root)entries.push(name);
  assert.deepEqual(entries.sort(),[catalogueKey,key].sort());
  await verify(result,hashes);
  assert.ok(state.max<=262144+28);
  for(const id of [key,catalogueKey]){
    const item=state.records.get(id);
    assert.equal(item.key.extractable,false);
    for(const n of fs.readdirSync(item.dir.path)){
      const bytes=fs.readFileSync(path.join(item.dir.path,n));
      assert.equal(bytes.includes("Staging check"),false);
      assert.equal(bytes.includes(Buffer.alloc(128,1)),false);
    }
  }
  await assert.rejects(root.getDirectoryHandle(key,{device:"other"}),{code:"STAGING_FOLDER_UNAVAILABLE"});
  await api.choose(device,null);
  state.allowed=false;
  await assert.rejects(root.getDirectoryHandle(key,{device}),{code:"STAGING_FOLDER_UNAVAILABLE"});
  await assert.rejects(root.removeEntry(key),{code:"STAGING_FOLDER_UNAVAILABLE"});
  state.allowed=true;
  const restored=await (await api.root()).getDirectoryHandle(key,{device});
  const file=await (await restored.getFileHandle("import.zip")).getFile();
  assert.equal(sha(new Uint8Array(await file.arrayBuffer())),normal.sha256);
  await root.removeEntry(catalogueKey,{recursive:true});
  await root.removeEntry(key,{recursive:true});
  assert.deepEqual(fs.readdirSync(parent.path),[]);
  assert.equal(state.records.size,0);
});

// Build only the authenticated suffix of a sealed file. The 28 bytes of IV and
// tag per frame put the physical 4 GiB crossing two frames before the logical one.
async function largeFolderFixture(t, tail) {
  const {api,parent,fs,path,state}=folders(t),root=await api.root(),device="paired",key=crypto.randomUUID();
  await api.choose(device,parent);
  await root.getDirectoryHandle(key,{create:true,device});
  const entry=state.records.get(key),filename=path.join(entry.dir.path,entry.prefix+"import.zip.bin");
  const block=262144, boundary=2**32, last=boundary/block, first=last-2;
  const bytes=Buffer.alloc(2*block+tail),frames=[];
  for(let i=0;i<bytes.length;i++)bytes[i]=i%251;
  for(let index=first;index<=last;index++){
    const iv=crypto.getRandomValues(new Uint8Array(12)),start=(index-first)*block;
    const additionalData=Buffer.from(`import.zip/${index}/${Number(index===last)}`);
    const cipher=await crypto.subtle.encrypt({name:"AES-GCM",iv,additionalData},entry.key,bytes.subarray(start,start+block));
    frames.push(iv,Buffer.from(cipher));
  }
  writeSparseTail(filename,first*(block+28),Buffer.concat(frames));
  assert.equal(fs.statSync(filename).size,boundary+tail+(last+1)*28);
  const reopen=async()=>{
    const dir=await (await api.root()).getDirectoryHandle(key,{device});
    return (await dir.getFileHandle("import.zip")).getFile();
  };
  t.after(async()=>{
    state.allowed=true;
    await root.removeEntry(key,{recursive:true});
    assert.ok(!state.records.has(key));
    assert.deepEqual(fs.readdirSync(parent.path),[]);
  });
  return {api,device,state,key,fs,filename,reopen,block,boundary,bytes};
}

test("encrypted folder resumes across 4 GiB after a lost acknowledgement and a storage switch",async t=>{
  const {api,device,state,key,reopen,block,boundary,bytes}=await largeFolderFixture(t,37);
  const file=await reopen(),size=boundary+37,base=boundary-2*block;
  assert.equal(file.size,size);
  assert.equal(file.encrypted,true);
  const cross=file.slice(-64).slice(10,-2);
  assert.deepEqual(Buffer.from(await new Response(cross.stream()).arrayBuffer()),bytes.subarray(-54,-2));

  // Model an already accepted prefix. Check every remaining byte and chunk
  // digest independently; the sparse prefix is never read or sent.
  const sent=[],progress=[],calls=[],endpoint="transfers/"+key;
  let offset=base+13;
  const upload=file=>ReaderUpload({key,file,binding:{size},report:step=>progress.push(step.done),
    async request(route,options){
      calls.push(route);
      if(route==="requests/"+key)return Response.json({id:null});
      if(route===endpoint){
        assert.equal(JSON.parse(options.body).size,size);
        return Response.json({size,offset,chunk_bytes:block});
      }
      if(route===endpoint+"/finish"){
        assert.equal(offset,size);
        return Response.json({id:"accepted"});
      }
      assert.equal(route,endpoint+"/chunks");
      const form=options.body,part=Buffer.from(await form.get("chunk").arrayBuffer());
      assert.equal(form.get("offset"),String(offset));
      assert.deepEqual(part,bytes.subarray(offset-base,offset-base+block));
      assert.equal(form.get("sha256"),sha(part));
      sent.push(offset);
      offset+=part.length;
      if(sent.length===2)throw TypeError("lost acknowledgement");
      return Response.json({size,offset});
    }});
  await assert.rejects(upload(file),/lost acknowledgement/);
  assert.equal(offset,boundary+13);
  assert.deepEqual(progress,[base+13,base+block+13]);
  await api.choose(device,null);
  state.allowed=false;
  await assert.rejects(reopen(),{code:"STAGING_FOLDER_UNAVAILABLE"});
  const fresh=await (await api.root()).getDirectoryHandle(crypto.randomUUID(),{create:true,device});
  assert.ok(fresh.files instanceof Map,"only new tasks switch to OPFS");
  state.allowed=true;
  const retry=calls.length;
  assert.equal((await upload(await reopen())).id,"accepted");
  assert.deepEqual(calls.slice(retry),["requests/"+key,endpoint,endpoint+"/chunks",endpoint+"/finish"]);
  assert.deepEqual(sent,[base+13,base+block+13,boundary+13]);
  assert.deepEqual(progress.slice(2),[boundary+13,size]);
});

test("an exact 4 GiB plaintext requires its authenticated empty final frame on reopen",async t=>{
  const {fs,filename,reopen,boundary,bytes}=await largeFolderFixture(t,0);
  const file=await reopen();
  assert.equal(file.size,boundary);
  assert.deepEqual(Buffer.from(await file.slice(-17).arrayBuffer()),bytes.subarray(-17));
  const end=fs.statSync(filename).size,fd=fs.openSync(filename,"r+"),tag=Buffer.alloc(1);
  try{
    assert.equal(fs.readSync(fd,tag,0,1,end-1),1);
    tag[0]^=1;
    assert.equal(fs.writeSync(fd,tag,0,1,end-1),1);
  }finally{fs.closeSync(fd);}
  await assert.rejects(reopen(),{name:"OperationError"});
  fs.truncateSync(filename,end-28);
  await assert.rejects(reopen(),{code:"STAGING_FOLDER_UNAVAILABLE"});
});

test("folder reads authenticate frames and cleanup never follows unrelated files",async t=>{
  const {api,parent,fs,path,state}=folders(t),root=await api.root(),key=crypto.randomUUID();
  await api.choose("paired",parent);
  const dir=await root.getDirectoryHandle(key,{device:"paired",create:true});
  await assert.rejects(dir.getFileHandle("../other",{create:true}),{code:"STAGING_FOLDER_UNAVAILABLE"});
  const writer=await ReaderArchive.writer(dir,{id:"preview",lineage:"list"});
  const asset=writer.stage(),stream=await asset.createWritable();
  const data=Buffer.alloc(262144*2,139);
  await stream.write(data);await stream.close();
  assert.deepEqual(Buffer.from(await (await asset.getFile()).arrayBuffer()),data);
  const {dir:{path:location},prefix}=state.records.get(key),file=path.join(location,prefix+"asset-1.bin");
  const original=fs.readFileSync(file);
  fs.writeFileSync(file,original.subarray(0,262144+28));
  await assert.rejects(asset.getFile());
  original[100]^=1;fs.writeFileSync(file,original);
  await assert.rejects(asset.getFile());
  await writer.abort();
  fs.writeFileSync(path.join(location,"keep.txt"),"user data");
  await root.removeEntry(key,{recursive:true});
  assert.deepEqual(fs.readdirSync(location),["keep.txt"]);
  assert.equal(fs.readFileSync(path.join(location,"keep.txt"),"utf8"),"user data");
});
