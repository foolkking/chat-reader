const test=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),vm=require("node:vm");
globalThis.fflate=require("../reader/vendor/fflate-0.8.3.js");
globalThis.FastTextExporter=require("../extension/fast-text.js");
for(const f of ["progress","routes","sha256","source-file","package","visible","zip-source","archive-source","batch-model"])require("../reader/"+f+".js");
function folder(){
  const files=new Map();return {files,async getFileHandle(name){return {
    async getFile(){return files.get(name);},async createWritable(){const parts=[];return {
      async write(b){parts.push(b);},async close(){files.set(name,new Blob(parts));},async abort(){files.delete(name);}
    };}
  };}};
}
function chat(id="source-1",body="Synthetic tide",extra={}){
  return {id,title:"Tides "+id,current_node:"n2",mapping:{
    n1:{parent:null,children:["n2"],message:{id:"m1",author:{role:"user"},content:{content_type:"text",parts:["Question"]}}},
    n2:{parent:"n1",children:[],message:{id:"m2",author:{role:"assistant"},content:{content_type:"text",parts:[body]},...extra}}
  }};
}
const zip=files=>new Blob([fflate.zipSync(Object.fromEntries(Object.entries(files).map(([k,v])=>[k,typeof v==="string"?new TextEncoder().encode(v):v])))]);
test("ZIP local source indexes unknown membership separately, builds only selected chat and keeps exact lineage",async()=>{
  const a=chat("one"),b=chat("two");a.project_id=null;b.project_id="project-b";
  const source=await ReaderLocalArchive.open(zip({"conversations.json":JSON.stringify([a,b,chat("three")])}),folder());
  assert.deepEqual(source.rows.map(r=>r.group),["unclassified","project:project-b","unknown"]);
  const result=await source.build("two",folder());
  const files=fflate.unzipSync(new Uint8Array(await result.file.arrayBuffer())),manifest=JSON.parse(Buffer.from(files["manifest.json"]));
  assert.equal(manifest.source_id,"two");assert.equal(result.partial,false);
  const lines=Buffer.from(files["reader/source.jsonl"]).toString().trim().split("\n").map(JSON.parse);
  assert.deepEqual(lines.map(r=>r.id),["m1","m2"]);assert.deepEqual(lines[1].source_path,["n2"]);assert.equal(lines[1].parent,"m1");
  assert.equal(result.sha256,require("node:crypto").createHash("sha256").update(new Uint8Array(await result.file.arrayBuffer())).digest("hex"));
});
test("official ZIP selected attachment bytes are verified; missing files are explicit partials, never fetched",async()=>{
  const c=chat("with-file","Data");
  c.mapping.n1.message.metadata={attachments:[{id:"file-123",name:"table.csv",mime_type:"text/csv"}]};
  const bytes=Buffer.from("a,b\n1,2\n");
  const source=await ReaderLocalArchive.open(zip({"conversations.json":JSON.stringify([c]),"file-123-table.csv":bytes,"unrelated.txt":"private-unselected"}),folder());
  const result=await source.build(c.id,folder());assert.equal(result.partial,false);
  const files=fflate.unzipSync(new Uint8Array(await result.file.arrayBuffer())),manifest=JSON.parse(Buffer.from(files["manifest.json"]));
  assert.equal(manifest.assets.length,1);assert.deepEqual(Buffer.from(files[manifest.assets[0].path]),bytes);
  assert.ok(!Object.keys(files).some(k=>k.includes("unrelated")));
  const missing=await ReaderLocalArchive.open(zip({"conversations.json":JSON.stringify([c])}),folder());
  const partial=await missing.build(c.id,folder());assert.equal(partial.partial,true);assert.equal(partial.losses.files,1);
  const text=await missing.build(c.id,folder(),{attachments:false});assert.equal(text.partial,false);
});
test("coverage counts distinct known missing assets, and text-only omits images without concealing missing text",async()=>{
  const c=chat("coverage");const attachment={id:"file-123",name:"missing.pdf"};
  for(const n of ["n1","n2"])c.mapping[n].message.metadata={attachments:[attachment]};
  c.mapping.n2.message.content.parts.push({content_type:"image_asset_pointer",asset_pointer:"unrecognized://fixture"});
  const open=()=>ReaderLocalArchive.open(zip({"conversations.json":JSON.stringify([c])}),folder());
  const all=await (await open()).build(c.id,folder());
  assert.deepEqual(all.coverage,{version:1,files:1,unidentified:true});assert(all.partial);
  const text=await (await open()).build(c.id,folder(),{attachments:false});assert(!text.partial);assert.equal(text.coverage.files,0);
  c.mapping.n2.message.content.parts.push({content_type:"unknown_body_kind"});
  const ambiguous=await (await open()).build(c.id,folder(),{attachments:false});assert(ambiguous.partial);assert.equal(ambiguous.losses.interactions,1);
});
test("official exports cannot invent a native demo screenshot; its named text survives and picture absence is explicit",async()=>{
 const marker="\uE200demo\uE201",c=chat("native-local",marker,{metadata:{content_references:[
   {category:"learning_block",matched_text:marker,data:{matched_type:"TIDE",content_type:"placeholder",content_is_placeholder:true}}
 ]}});
 const source=await ReaderLocalArchive.open(new Blob([JSON.stringify([c])]),folder());
 const built=await source.build(c.id,folder()),files=fflate.unzipSync(new Uint8Array(await built.file.arrayBuffer()));
 assert(built.partial);assert.equal(built.losses.interactions,1);assert.match(Buffer.from(files["conversation.md"]).toString(),/TIDE/);
 assert.equal((await source.build(c.id,folder(),{attachments:false})).partial,false);
});
test("only explicit names for proven archive project IDs are offered; optional names never confer membership",async()=>{
  const rows=[
    {...chat("one"),project_id:"a",project_name:"潮汐研究"}, {...chat("two"),project_id:"a",project_title:"潮汐研究"},
    {...chat("three"),project_id:"b"}, {...chat("four"),project_id:"c",project_name:"First title"},
    {...chat("five"),gizmo_id:"b",project_title:"Personal GPT"}, {...chat("six"),project_id:"opaque",project_name:"opaque"},
  ];
  const catalogue=JSON.stringify(rows),dir=[{id:"b",name:"天体力学"},{project_id:"c",title:"Contradiction"},
    {id:"a",name:"潮汐研究"},{id:"not-selected",name:"Other"}];
  const parsed=await ReaderLocalArchive.open(zip({"data/conversations.json":catalogue,
    "data/projects.json":JSON.stringify(dir),"elsewhere/projects.json":JSON.stringify([{id:"b",name:"Wrong suite"}])}),folder());
  assert.deepEqual(parsed.groups,{"project:a":"潮汐研究","project:b":"天体力学"});
  assert.equal(parsed.rows.find(r=>r.id==="five").group,"unknown");
  const plain=await ReaderLocalArchive.open(new Blob([catalogue]),folder());assert.deepEqual(plain.groups,{"project:a":"潮汐研究","project:c":"First title"});
  for(const optional of ["{}",'[{"id":"b","name":"partial"},', '[{"id":"b","name":"one","name":"two"}]']){
    const s=await ReaderLocalArchive.open(zip({"conversations.json":catalogue,"projects.json":optional}),folder());
    assert.deepEqual(s.groups,plain.groups);assert.equal(s.rows.length,rows.length);
  }
});
test("local archive accepts a message over old 2 MiB and source over 8 MiB without an arbitrary conversation limit",async()=>{
  const body="潮汐星图".repeat(750000),data=chat("large",body);
  const source=await ReaderLocalArchive.open(new Blob([JSON.stringify([data])]),folder());
  assert.equal(source.rows.length,1);
  const result=await source.build("large",folder()),files=fflate.unzipSync(new Uint8Array(await result.file.arrayBuffer()));
  const lines=Buffer.from(files["reader/source.jsonl"]).toString().trim().split("\n").map(JSON.parse),md=Buffer.from(files["conversation.md"]);
  assert.equal(md.subarray(lines[1].offset,lines[1].offset+lines[1].bytes).toString(),body);
});
test("ZIP rejects traversal, symlinks, duplicated names and corrupt contents before claiming success",async()=>{
  await assert.rejects(()=>ReaderZipSource.open(zip({"../outside":"bad"})),/archive-format/);
  const raw=new Uint8Array(await zip({"one":"payload"}).arrayBuffer()),v=new DataView(raw.buffer);
  let central=raw.findIndex((_,i)=>i+4<=raw.length&&v.getUint32(i,true)===0x02014b50);
  const symlink=raw.slice(),sv=new DataView(symlink.buffer);sv.setUint32(central+38,0xa1ff0000,true);
  await assert.rejects(()=>ReaderZipSource.open(new Blob([symlink])),/archive-format/);
  const corrupt=raw.slice(),cv=new DataView(corrupt.buffer);cv.setUint32(central+16,0,true);
  const source=await ReaderZipSource.open(new Blob([corrupt])),dir=folder();
  await assert.rejects(async()=>source.extract(source.members.get("one"),await dir.getFileHandle("out")),/archive-format/);
  assert.equal(dir.files.has("out"),false);
});
function measuredFile(blob) {
  const reads=[];
  return {size:blob.size,reads,slice(start,end){reads.push(end-start);return blob.slice(start,end);}};
}
test("a classic ZIP with exactly 65535 entries needs no ZIP64 locator and uses bounded catalogue reads",async()=>{
  // Fixed-width empty entries keep the fixture small and independent of any writer's ZIP64 policy.
  const count=65535,offset=count*35,length=count*51,end=offset+length;
  const data=Buffer.alloc(end+22);
  for(let i=0;i<count;i++){
    const at=i*35,central=offset+i*51,name=String(i).padStart(5,"0");
    data.writeUInt32LE(0x04034b50,at);data.writeUInt16LE(20,at+4);
    data.writeUInt16LE(5,at+26);data.write(name,at+30);
    data.writeUInt32LE(0x02014b50,central);data.writeUInt16LE(20,central+6);
    data.writeUInt16LE(5,central+28);data.writeUInt32LE(at,central+42);data.write(name,central+46);
  }
  data.writeUInt32LE(0x06054b50,end);data.writeUInt16LE(count,end+8);data.writeUInt16LE(count,end+10);
  data.writeUInt32LE(length,end+12);data.writeUInt32LE(offset,end+16);
  const file=measuredFile(new Blob([data])),source=await ReaderZipSource.open(file);
  assert.equal(source.members.size,count);assert.equal(source.members.get("65534").at,offset-35);
  assert.ok(file.reads.length<32);assert.ok(file.reads.every(size=>size<=256*1024));
  data.writeUInt16LE(count-1,end+8);
  await assert.rejects(()=>ReaderZipSource.open(new Blob([data])),/archive-format/);
  data.writeUInt16LE(count,end+8);data.writeUInt32LE(0xffffffff,end+16);
  await assert.rejects(()=>ReaderZipSource.open(new Blob([data])),/archive-format/);
});
test("ZIP64 reads offsets above 4 GiB exactly and rejects inconsistent end records",async()=>{
  // Model an unselected prefix without allocating it. All offsets below are absolute.
  const at=2**32+37,local=Buffer.alloc(31),entry=Buffer.alloc(59),wide=Buffer.alloc(56);
  const locator=Buffer.alloc(20),end=Buffer.alloc(22);
  local.writeUInt32LE(0x04034b50);local.writeUInt16LE(20,4);local.writeUInt16LE(1,26);local.write("a",30);
  entry.writeUInt32LE(0x02014b50);entry.writeUInt16LE(45,6);entry.writeUInt16LE(1,28);
  entry.writeUInt16LE(12,30);entry.writeUInt32LE(0xffffffff,42);entry.write("a",46);
  entry.writeUInt16LE(1,47);entry.writeUInt16LE(8,49);entry.writeBigUInt64LE(BigInt(at),51);
  wide.writeUInt32LE(0x06064b50);wide.writeBigUInt64LE(44n,4);wide.writeUInt16LE(45,14);
  wide.writeBigUInt64LE(1n,24);wide.writeBigUInt64LE(1n,32);wide.writeBigUInt64LE(59n,40);
  wide.writeBigUInt64LE(BigInt(at+31),48);
  locator.writeUInt32LE(0x07064b50);locator.writeBigUInt64LE(BigInt(at+90),8);locator.writeUInt32LE(1,16);
  end.writeUInt32LE(0x06054b50);end.writeUInt16LE(1,8);end.writeUInt16LE(1,10);
  end.writeUInt32LE(59,12);end.writeUInt32LE(0xffffffff,16);
  function file(){
    const suffix=new Blob([Buffer.alloc(65557),local,entry,wide,locator,end]);
    const base=at-65557;
    return {size:base+suffix.size,slice(start,stop){assert.ok(start>=base);return suffix.slice(start-base,stop-base);}};
  }
  const z=await ReaderZipSource.open(file()),member=z.members.get("a");
  assert.equal(member.at,at);
  assert.equal((await z.extract(member,await folder().getFileHandle("out"))).size,0);
  wide.writeBigUInt64LE(45n,4);
  await assert.rejects(()=>ReaderZipSource.open(file()),/archive-format/);
});
test("stored and deflated members use bounded I/O and retain all bytes across input and output boundaries",async()=>{
  const input=require("node:crypto").randomBytes(1024*1024+101);
  for(const [level,bytes] of [[0,input],[6,input],[6,Buffer.alloc(5*1024*1024+37,97)]]){
    const file=measuredFile(new Blob([fflate.zipSync({"文件.bin":bytes},{level})]));
    const source=await ReaderZipSource.open(file),parts=[],reports=[];
    const handle={async createWritable(){return {
      async write(b){assert.ok(b.byteLength<=256*1024);parts.push(Uint8Array.from(b));},
      async close(){},async abort(){assert.fail("unexpected abort");}
    };},async getFile(){return Buffer.concat(parts);}};
    const result=await source.extract(source.members.get("文件.bin"),handle,e=>reports.push(e.done));
    assert.deepEqual(result,bytes);assert.equal(reports.at(-1),bytes.length);
    assert.ok(file.reads.length<20);assert.ok(file.reads.every(size=>size<=256*1024));
    assert.ok(parts.length<=Math.ceil(bytes.length/(256*1024)));
  }
});
test("pausing a selected archive interrupts the current asset and the final package without a sealed ZIP",async()=>{
  const c=chat("pause");
  c.mapping.n1.message.metadata={attachments:[{id:"file-large",name:"data.bin"}]};
  const file=zip({"conversations.json":JSON.stringify([c]),"file-large-data.bin":Buffer.alloc(4*1024*1024,65)});
  const source=await ReaderLocalArchive.open(file,folder());
  for(const stage of ["asset","package"]){
    const dir=folder();let paused=false,events=0;
    await assert.rejects(()=>source.build(c.id,dir,{
      check(){if(paused)throw new DOMException("Paused","AbortError");},
      report(step){if(step.stage===stage){events++;paused=true;}}
    }),{name:"AbortError"});
    assert.equal(events,1);assert.equal(dir.files.has("import.zip"),false);
    if(stage==="asset")assert.equal(dir.files.has("asset-1"),false);
  }
  const result=await source.build(c.id,folder());
  assert.equal(result.partial,false);
});
test("catalogue rejects duplicate source identities and aborted reads retain no claimed result",async()=>{
  await assert.rejects(()=>ReaderLocalArchive.open(new Blob([JSON.stringify([chat(),chat()])]),folder()),/source-format/);
  let n=0;await assert.rejects(()=>ReaderLocalArchive.open(new Blob([JSON.stringify([chat()])]),folder(),()=>{if(++n>2)throw Error("cancelled");}),/cancelled/);
});
test("fixed batch plan is account-scoped, holds cross-project ids and never changes existing destination",()=>{
  const device={id:"device",user:"owner",origin:"https://reader.test"},source={kind:"archive",scope:"digest"};
  const plan=ReaderBatch.create({device,origin:device.origin,source,rows:[{id:"a",title:"Same name",group:"unknown"},{id:"b",title:"Same name",group:"project:p"}],
    targets:{unknown:null,"project:p":"00000000-0000-4000-8000-000000000001"},attachments:true});
  assert.notEqual(plan.items[0].key,plan.items[1].key);assert.equal(plan.items[1].project,"00000000-0000-4000-8000-000000000001");
  assert.ok(ReaderBatch.owned(plan,device,device.origin));
  assert.ok(!ReaderBatch.owned(plan,{...device,user:"other"},device.origin));
  assert.ok(!ReaderBatch.owned(plan,device,"https://other.test"));
  const jobs=[{key:plan.items[0].key,device:"device",phase:"done",active:false}];
  assert.deepEqual(ReaderBatch.candidates(plan,jobs).map(r=>r.id),["b"]);
  assert.deepEqual(ReaderBatch.candidates(plan,jobs,true),[]); // retry failures must not silently start unsubmitted rows
  jobs.push({key:plan.items[1].key,device:"device",phase:"upload-paused",active:false,packageReady:true});
  assert.deepEqual(ReaderBatch.candidates(plan,jobs,true).map(r=>r.id),["b"]);
  assert.throws(()=>ReaderBatch.create({device,origin:device.origin,source,rows:[{id:"a",group:"unknown"},{id:"a",group:"unknown"}],targets:{unknown:null}}));
  assert.ok(!JSON.stringify(plan).includes("mapping\""));
});
test("source workspace never guesses a default workspace or exposes its session credentials",async()=>{
  const {JSDOM}=require("jsdom"),dom=new JSDOM('<nav><a href="/c/one">One</a><a href="/g/g-p-two/c/two">Two</a></nav>',{url:"https://chatgpt.com/"});
  const listeners=[],sent=[],session={accessToken:"not-a-real-token",user:{id:"user-one"},account:{id:"workspace-one"}};
  const env=vm.createContext({document:dom.window.document,location:dom.window.location,URL,TextEncoder,crypto:require("node:crypto").webcrypto,
    fetch:async()=>Response.json(session),chrome:{runtime:{id:"test",onMessage:{addListener:f=>listeners.push(f)},sendMessage:m=>{sent.push(m);return Promise.resolve();}}}});
  vm.runInContext(fs.readFileSync("reader/routes.js","utf8"),env);vm.runInContext(fs.readFileSync("reader/workspace.js","utf8"),env);
  vm.runInContext("ReaderWorkspace({capture:()=>Promise.resolve(),busy:()=>false})",env);
  const discover=()=>new Promise(resolve=>listeners[0]({kind:"reader-batch-discover"},{id:"test"},resolve));
  const r=await discover();assert.equal(r.rows.length,2);assert.equal(r.complete,false);assert.match(r.scope,/^[a-f0-9]{64}$/);
  assert.ok(!JSON.stringify(r).includes("not-a-real-token"));assert.ok(!JSON.stringify(r).includes("user-one"));assert.equal(sent.length,0);
  delete session.account;const partial=await discover();assert.equal(partial.scope,null);assert.equal(partial.rows.length,2);
  dom.window.close();
});

test("workspace ZIP lookup uses the exact decoded member, never a same-name file",async()=>{
  const c=chat("workspace","[Report](sandbox:/workspace/run/report%201.zip)\n[Again](sandbox:/workspace/run/report%201.zip)");
  for(const exact of [true,false]){
    const source=await ReaderLocalArchive.open(zip({"conversations.json":JSON.stringify([c]),"other/report 1.zip":"wrong",
      ...(exact?{"workspace/run/report 1.zip":"correct"}:{})}),folder());
    const result=await source.build(c.id,folder()),files=fflate.unzipSync(new Uint8Array(await result.file.arrayBuffer()));
    const manifest=JSON.parse(Buffer.from(files["manifest.json"]));
    assert.equal(result.partial,!exact);assert.equal(result.losses.files,exact?0:1);assert.equal(manifest.assets.length,exact?1:0);
    if(exact)assert.equal(Buffer.from(files[manifest.assets[0].path]).toString(),"correct");
    else assert.equal(Buffer.from(files["conversation.md"]).toString().split(" [unavailable]").length,3);
  }
});

test("local ZIP resolves unique attachment IDs once and never guesses between duplicate basenames or remote images",async()=>{
  const c=chat("local-index","![gallery](https://images.openai.com/never-fetch) `![sample](assets/ghost.png)`");
  c.mapping.n1.message.metadata={attachments:[
    {id:"file-one",name:"one.txt"},{id:"file-two",name:"two.txt"},{id:"file-three",name:"three.txt"}]};
  const source=await ReaderLocalArchive.open(zip({"conversations.json":JSON.stringify([c]),
    "a/file-one-one.txt":"first","a/file-two-two.txt":"ambiguous","b/file-two-two.txt":"ambiguous again",
    "a/file-three":"by ID","b/file-three-three.txt":"by name"}),folder());
  const result=await source.build(c.id,folder()),files=fflate.unzipSync(new Uint8Array(await result.file.arrayBuffer()));
  const rows=Buffer.from(files["reader/source.jsonl"]).toString().trim().split("\n").map(JSON.parse);
  assert.equal(rows[0].assets.length,1);
  assert.equal(Buffer.from(files[rows[0].assets[0]]).toString(),"first");
  assert.deepEqual(rows[1].assets,[]);
  assert.equal(result.partial,true);assert.equal(result.losses.files,3);
  const body=Buffer.from(files["conversation.md"]).toString();
  assert.doesNotMatch(body,/never-fetch|attachment:|ambiguous/);
  assert.match(body,/`\!\[sample\]\(assets\/ghost\.png\)`/);
});
