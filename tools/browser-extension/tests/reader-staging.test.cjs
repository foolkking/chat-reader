// Count pending writes as well as closed files. An atomic OPFS writable consumes
// space before its new file becomes visible to getFile().
const test = require("node:test"), assert = require("node:assert/strict");
const {createHash} = require("node:crypto");
globalThis.fflate = require("../reader/vendor/fflate-0.8.3.js");
globalThis.FastTextExporter = require("../extension/fast-text.js");
for (const name of ["progress","routes","sha256","source-file","package","visible","zip-source","archive-source"])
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
