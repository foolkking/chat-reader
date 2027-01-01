require("../scripts/i18n-env.cjs");
require("../reader/visible.js");
const {test}=require("node:test");
const assert=require("node:assert/strict");
const {createHash}=require("node:crypto");
const MarkdownIt=require("markdown-it");
const JSZip=require("../extension/jszip.min.js");
const {unzipSync}=require("../reader/vendor/fflate-0.8.3.js");
const api=require("../extension/fast-text.js");
const {capture}=require("./support/reader-wire.cjs");
const {archive,ordinary,example,message,mermaid,sandbox,origin,tiny,svg,gif}=require("./support/reader-archive-case.cjs");
const sha=bytes=>createHash("sha256").update(bytes).digest();
const markdown=new MarkdownIt();

// Parse the result with a renderer independent of the exporter's source
// scanner. In particular a link shown *as code* is not a file reference.
function targets(body){
  const paths=[];
  for(const block of markdown.parse(body,{}))for(const t of block.children||[]){
    if(t.type!=="image"&&t.type!=="link_open")continue;
    const url=t.attrGet(t.type==="image"?"src":"href");
    assert.ok(url,"an empty destination would navigate back to conversation.md");
    paths.push(decodeURIComponent(url));
  }
  return paths;
}
async function extract(bytes){
  assert.ok(bytes?.length);
  const files=unzipSync(bytes),zip=await JSZip.loadAsync(bytes,{checkCRC32:true});
  assert.deepEqual(Object.keys(zip.files).sort(),Object.keys(files).sort());
  const names=new Set();
  for(const [path,entry] of Object.entries(zip.files)){
    if(entry.dir)continue;
    assert.doesNotMatch(path,/(?:^|\/)\.\.?(?:\/|$)|^\/|[\\:*?"<>|]/);
    assert.ok(Buffer.byteLength(path.split("/").at(-1))<=255);
    assert.ok(!names.has(path.toLowerCase()),path);
    names.add(path.toLowerCase());
    const raw=await entry.async("nodebuffer");
    assert.ok(raw.equals(files[path]),path);
    files[path]=raw;
  }
  const manifest=JSON.parse(files["manifest.json"]);
  const paths=manifest.assets.map(a=>a.path);
  assert.equal(paths.length,new Set(paths).size);
  assert.deepEqual(new Set(paths),new Set(Object.keys(files).filter(n=>/^(assets|files)\/.+/.test(n))));
  return {files,manifest,paths,md:files["conversation.md"].toString()};
}
async function reader(run){
  const out=await extract(run.bytes),{files,manifest,paths}=out;
  assert.equal(manifest.version,"reader-chat-v1");
  assert.deepEqual(Object.keys(files).sort(),["reader/source.jsonl","manifest.json","conversation.md",...paths].sort());
  const rows=files["reader/source.jsonl"].toString().trim().split("\n").map(JSON.parse);
  const used=new Set(),bodies={},refs={};
  for(const row of rows){
    const bytes=files["conversation.md"].subarray(row.offset,row.offset+row.bytes);
    assert.equal(sha(bytes).toString("hex"),row.sha256);
    const body=bodies[row.id]=bytes.toString();
    refs[row.id]=targets(body);
    assert.equal(row.assets.length,new Set(row.assets).size);
    assert.deepEqual(new Set(refs[row.id]),new Set(row.assets),row.id);
    for(const path of row.assets)used.add(path);
  }
  assert.deepEqual(used,new Set(paths));
  for(const {path,root} of manifest.assets){
    let digest=Buffer.alloc(32);
    for(let i=0;i<files[path].length;i+=262144)
      digest=sha(Buffer.concat([digest,files[path].subarray(i,i+262144)]));
    assert.equal(digest.toString("hex"),root,path);
  }
  return {...out,bodies,refs,rows};
}
function common(md,files){
  for(const literal of [message,mermaid,"| 上海 | 42 |","统计口径","`"+example+"`","> "+example,"> "+sandbox])
    assert.ok(md.includes(literal),literal);
  assert.match(md,/图 hidden.*图 a.*图 gone/);
  assert.match(md,/轮播末尾/);
  assert.doesNotMatch(md,/images\.openai\.com\/(gone|hidden|carousel)|\]\(\)/);
  for(const data of [tiny,svg,gif])assert.ok(Object.values(files).some(bytes=>data.equals(bytes)));
}
test("Reader ZIP: every indexed message resolves, originals survive, gallery, CSV, card and AppBlock are in place",async()=>{
  const {run,requests,payloads}=await archive();
  const {files,md,manifest,rows,bodies,refs}=await reader(run);
  common(md,files);
  assert.deepEqual(rows.map(r=>r.id),["u","a","table","card","broken","unknown"]);
  assert.deepEqual(run.finish.losses,{files:1,interactions:2,links:0});
  assert.equal(manifest.partial,true);
  assert.doesNotMatch(md,/PRIVATE_|synthetic-only|oaiusercontent|learning:\d|attachment:|datatable:/);
  assert.equal(refs.u.length,4);
  assert.deepEqual(refs.u.slice(0,3).map(n=>files[n].toString()),["first file","second file","portable"]);
  assert.ok(files[refs.u[3]].equals(payloads.picture));
  assert.ok(payloads.picture.length>1024*1024);
  assert.equal(refs.a.length,8);
  assert.equal(refs.a[0],refs.a[4]);
  assert.equal(refs.a[6],refs.a[7]);
  assert.equal(files[refs.a[6]].toString(),payloads.generated);
  assert.match(bodies.a,/\[图 gone\] \[unavailable\]/);
  assert.equal(files[refs.table[0]].toString(),payloads.dataframe);
  assert.ok(files[refs.table[1]].equals(tiny));
  assert.match(bodies.card,/卡片之前[^]*!\[Interactive card\][^]*卡片文字[^]*其他状态[^]*!\[Interactive app\][^]*AppBlock 静态内容[^]*卡片之后/);
  assert.equal(refs.card.length,3);
  assert.equal(bodies.broken,"未渲染时的可检索文字");
  assert.match(bodies.unknown,/前文 \[新组件 unavailable\] 后文/);
  const images=requests.filter(r=>r.url.startsWith(origin));
  assert.equal(images.filter(r=>r.url===origin+"a").length,1);
  assert.ok(images.every(r=>r.side==="host"&&!r.url.endsWith("/not-an-image")));
  const interpreter=requests.filter(r=>r.url.includes("interpreter/download"));
  assert.deepEqual(interpreter.map(r=>new URL(r.url).searchParams.get("sandbox_path")),
    ["/mnt/data/结果 #1 (2).csv","/mnt/data/%E7%BB%93%E6%9E%9C%20%231%20(2).csv"]);
});
test("Reader excerpt sends only the selected middle messages and their files for review",async()=>{
  const {run,requests,payloads}=await archive({excerptCount:2,hostExtended:true,excerptIndexes:[1,2]});
  const {files,md,rows,refs,paths}=await reader(run);
  assert.deepEqual(rows.map(row=>row.id),["a","table"]);
  assert.equal(refs.a.length,8);
  assert.equal(refs.table.length,2);
  assert.equal(files[refs.a[6]].toString(),payloads.generated);
  assert.equal(files[refs.table[0]].toString(),payloads.dataframe);
  assert.ok(md.includes(mermaid));
  assert.match(md,/图 gone\] \[unavailable\]/);
  assert.doesNotMatch(md,/普通文字|卡片文字|AppBlock|未渲染|新组件|PRIVATE_/);
  assert.deepEqual(new Set(targets(md)),new Set(paths));
  assert.ok(!requests.some(r=>/\/(?:picture|first|second|unicode|card)$/.test(r.url)));
  assert.equal(run.binding.excerpt,true);
  assert.equal(run.binding.sha256,sha(run.bytes).toString("hex"));
  assert.deepEqual(run.jobs.map(j=>j.phase),["append-ready"]);
});
test("a batch recapture with a later same-name file preserves every prior Reader message and asset fingerprint",async()=>{
  const previous=await reader((await archive()).run);
  const next=await reader((await archive({continued:true,batch:true})).run);
  assert.equal(next.rows.length,previous.rows.length+1);
  assert.deepEqual(next.rows.slice(0,-1),previous.rows);
  assert.equal(next.rows.at(-1).parent,previous.rows.at(-1).id);
  assert.ok(next.bodies.next.includes("新增的消息"));
  assert.equal(next.refs.next.length,1);
  const [path]=next.refs.next;
  assert.ok(!previous.paths.includes(path));
  assert.equal(next.files[path].toString(),"new file");
  assert.deepEqual(next.manifest.assets.filter(a=>a.path!==path),previous.manifest.assets);
});
test("ordinary JSZip export: portable attachment names, full CSV, repeated local references, failure warnings",async()=>{
  const {zip}=await ordinary(),{files,md,manifest,paths}=await extract(zip);
  common(md,files);
  const refs=targets(md);
  assert.deepEqual(new Set(refs),new Set(paths));
  assert.equal(refs.length,paths.length+2);
  assert.equal(paths.filter(p=>p.startsWith("files/报告")).length,3);
  assert.deepEqual(paths.filter(p=>p.startsWith("files/报告")).map(p=>files[p].toString()),["x\n1\n","x\n2\n","x\n3\n"]);
  assert.equal(files["files/结果__1__2_.csv"].toString(),"answer,2\n");
  assert.ok(files["assets/picture.png"].length>1024*1024);
  assert.ok(paths.includes("files/_NUL.txt"));
  assert.equal(files["files/数据表.csv"].toString(),"city,n\n上海,42\n");
  assert.match(md,/缺件（未能下载）/);
  assert.equal(manifest.warnings.length,2);
  assert.match(manifest.warnings.join("\n"),/410/);
  assert.match(manifest.warnings.join("\n"),/expired/);
});
test("quoted, indented, HTML and inline code never own resources, including dangling literals",()=>{
  const src="[x](sandbox:/mnt/data/code.csv)";
  const literals=["`"+src+"`","> - ~~~md\n> "+src+"\n> ~~~","    "+src,"`` a ` "+src+" ``",
    `<pre>\n${src}\n\n${src}\n</pre>`,`<code>${src}</code>`,"> ```md\n> "+example+"\n> ```"];
  const body=[...literals,"[a](<sandbox:/mnt/data/tide (1).csv>)","[b](sandbox:/mnt/data/tide%20(1).csv)"].join("\n\n");
  const jobs=new Map(),plan=ReaderVisible.assetPlan(body,jobs,api);
  assert.equal(jobs.size,1);
  plan.set([...jobs.values()][0],"assets/tide.csv");
  assert.equal(plan.render(false),[...literals,"[a](assets/tide.csv)","[b](assets/tide.csv)"].join("\n\n"));
});
test("no inline screenshot lost when static output ends inside an unclosed code example",()=>{
  const body="正文\n\n```js\n"+example+"\n![shot](assets/shot.png)";
  const plan=ReaderVisible.assetPlan(body,new Map(),api,new Set(["assets/shot.png"]));
  const result=plan.render(false);
  assert.deepEqual(targets(result),["assets/shot.png"]);assert.ok(result.includes(body));
});
test("non-asset pages, credentials, stale Reader IDs and non-image responses cannot become local pictures",async()=>{
  const run=await capture({image:false,text:"Question",answerText:[
    "![page](https://outside.invalid/page)","![fake](https://images.openai.com/fake)",
    "![signed](https://images.openai.com/private?sig=SECRET)","[x](assets/ghost.png)",
    "[unsafe](cr-asset:anything)","`[literal](assets/ghost.png)`"
  ].join("\n\n"),media:async url=>{
    if(url.startsWith(origin))return new Response("<!doctype html><body>error</body>");
  }});
  const {refs,bodies,manifest}=await reader(run);
  assert.equal(manifest.partial,true);assert.deepEqual(refs.a,[]);
  assert.doesNotMatch(bodies.a,/SECRET|outside\.invalid|cr-asset:|fake\]\(/);
  assert.ok(bodies.a.includes("`[literal](assets/ghost.png)`"));
});
test("invalid sandbox paths and unknown media tokens degrade in both ZIPs, with code byte-for-byte intact",async()=>{
  const bad=["[递归](sandbox:/mnt/data/%2E%2E/secret.txt)","[未知](attachment:absent)",
    "![丢图](asset:absent)","[空表](datatable:absent)","![路径](assets/absent.svg)"].join(" ");
  const literals="`"+bad+"`\n\n```markdown\n"+bad+"\n![真实同名](asset:picture)\n```";
  const tail=bad+"\n\n"+literals;
  const run=await capture({image:false,text:"Question",answerText:tail});
  const result=await reader(run);
  assert.deepEqual(result.refs.a,[]);
  assert.equal(run.finish.losses.links,4);
  assert.equal(run.finish.losses.files,0);
  assert.equal(run.sourceRequests.length,2);
  const plain=await extract((await ordinary({tail})).zip);
  assert.deepEqual(new Set(targets(plain.md)),new Set(plain.paths));
  for(const body of [plain.md,result.bodies.a]){
    assert.ok(body.includes(literals));
    const prose=body.replace(literals,"");
    assert.doesNotMatch(prose,/absent|secret\.txt|真实同名/);
    for(const name of ["递归","未知","丢图","空表","路径"])assert.ok(prose.includes(name),name);
  }
});
test("15,000 colliding file names require linear set probes, including explicit suffixes and case variants",()=>{
  let probes=0;
  class CountingSet extends Set{has(key){probes++;return super.has(key);}}
  const taken=new CountingSet(["files/报告-2.txt","files/报告-4.txt"]),allocate=api.fileMembers(taken);
  let path;
  for(let i=0;i<15000;i++)path=allocate(i%2?"报告.TXT":"报告.txt");
  assert.equal(path,"files/报告-15002.TXT");
  assert.equal(taken.size,15002);
  assert.ok(probes<=30002,String(probes));
  assert.equal(allocate("e\u0301.txt"),"files/é.txt");
  assert.equal(allocate("é.txt"),"files/é-2.txt");
  assert.equal(allocate(".txt"),"files/_.txt");
  assert.equal(allocate(".txt"),"files/_-2.txt");
});
test("native visualizations replace only the real slot, including quote depth, and keep their original position",async()=>{
  const literal="`![Example](learning:0)`";
  const answerText=literal+"\n\nBefore\n\nNative demonstration\n\nAfter";
  const nativeRefs=[{category:"learning_block",matched_text:"Native demonstration",
    data:{widget_type:"learning_viz",matched_type:"TIDE",content_type:"placeholder"}}];
  const run=await capture({image:false,text:"Question",answerText,nativeRefs,
    nativeCapture:async()=>[{index:0,blob:new Blob([tiny],{type:"image/png"}),text:"Tide 19"}]});
  const {bodies,refs}=await reader(run);
  assert.ok(bodies.a.includes(literal));assert.equal(refs.a.length,1);
  assert.match(bodies.a,/Before[^]*!\[Native interactive visualization\]\(assets\/[^]*Tide 19[^]*After/);
  assert.equal(api.nativePicture("> ![slot](learning:0)",0,"shot\ncaption"),"> shot\n> caption");
});
test("saved edits are fenced safely, incomplete or ambiguous fences retain their original text",()=>{
  const source=(text,edit)=>({id:"code",author:{role:"assistant"},content:{content_type:"text",parts:[text]},
    metadata:{code_blocks:{0:{edited:true,language:"js",content:edit}}}});
  const original="Before\n```js\nno()\n```\nAfter";
  const edit="yes()\n```\n[demo](sandbox:/mnt/data/example.txt)";
  const row=source(original,edit);
  assert.equal(api.navigationHint(row),undefined);
  const md=api.records([row]).messages[0].md;
  assert.equal(md,"Before\n````js\n"+edit+"\n````\nAfter");
  assert.deepEqual([...api.sandboxLinks(md)],[]);
  for(const text of ["```js\nno()","```py\nno()\n```","> ```js\n> no()\n> ```"])
    assert.equal(api.records([source(text,edit)]).messages[0].md,text);
});
test("map details, writing, code, formulas and unknown widgets retain searchable text without raw JSON",()=>{
  const ref=(category,data)=>api.applyReferences("前文\n\n#slot\n\n后文",[{type:"client_defined_widget",matched_text:"#slot",category,data}]);
  assert.match(ref("map",{points:[{entity:{name:"海边",address:"测试路",latitude:0,longitude:121}}]}),/海边 · 测试路 · 0, 121/);
  assert.match(ref("writing_block",{subject:"标题",content:"**正文**"}),/标题\n\n\*\*正文\*\*/);
  assert.match(ref("code_block",{language:"ts",content:"const x = '```';"}),/````ts\nconst x = '```';\n````/);
  assert.match(ref("learning_block",{content_type:"canonical_formula",content:"a^2+b^2=c^2"}),/\$\$\na\^2\+b\^2=c\^2\n\$\$/);
  assert.equal(ref("future",{title:"实验",content:"PRIVATE"}),"前文\n\n[实验 unavailable]\n\n后文");
});
test("ordinary card ZIP keeps local JSON opt-in, preserves a safe render fallback and original image bytes",async()=>{
  const {runExport}=require("../scripts/edge-harness.cjs");
  const code='DIL.render(__dil.jsx("card",{},__dil.jsx("text",{},"可检索卡片")))';
  const msg={id:"demo",author:{role:"assistant"},content:{content_type:"text",parts:[code]},
    metadata:{model_dil_v2:{code,constants:{image_url:origin+"demo"},fallbackMarkdown:"可检索卡片"}}};
  const raw={conversation_id:"synthetic-card",current_node:"n",title:"Card",
    mapping:{n:{parent:null,children:[],message:msg}}};
  for(const debug of [true,false]){
    const {zip}=await runExport(raw,{realZip:true,storage:{"chatExport.uiFolder":String(debug)},
      message:m=>m.type==="archive:image"?{type:"image/png",data:tiny.toString("base64")}:undefined,
      fault:debug?undefined:"png"});
    const files=await JSZip.loadAsync(zip,{checkCRC32:true});
    const body=await files.file("conversation.md").async("text");
    assert.match(body,/可检索卡片/);
    assert.doesNotMatch(body,/DIL\.render/);
    for(const path of targets(body))assert.ok(files.file(path),path);
    assert.ok((await files.file("assets/ui-demo-1.png").async("nodebuffer")).equals(tiny));
    assert.equal(!!files.file("manifest.json"),debug);
    assert.equal(!!files.file("ui/msg-demo.json"),debug);
    if(debug){
      const record=JSON.parse(await files.file("ui/msg-demo.json").async("text"));
      assert.equal(record.localAssets[origin+"demo"],"assets/ui-demo-1.png");
      assert.equal(record.dil.code,code);
    }else assert.doesNotMatch(body,/assets\/card-/);
  }
});
test("gallery results download content URLs, never their source pages, and skip non-image login responses",async()=>{
  const images=[{image_result:{url:"https://site.invalid/store",content_url:origin+"one"}},{content_url:origin+"two"}];
  const appData={opGenui:{componentResults:{a:{componentName:"Gallery",state:{images}},
    b:{componentName:"Carousel",state:{images}},c:{componentName:"Citation",state:{images:[{content_url:"https://site.invalid"}]}}}}};
  const urls=api.dilImageUrls({appData,constants:{page_url:"https://site.invalid/page",product_url:"https://site.invalid/product"}});
  assert.deepEqual(urls,[origin+"one",origin+"two"]);
  const results=await api.downloadUrls({urls,fetchImage:async url=>new Blob([url.endsWith("one")?svg:"<html>expired</html>"],{type:"image/png"})});
  assert.equal(results[0].path,"assets/ui-1.svg");
  assert.ok(results[1].error);assert.equal(results[1].path,undefined);
  const ctrl=new AbortController();ctrl.abort();
  await assert.rejects(api.downloadUrls({urls,signal:ctrl.signal}),{name:"AbortError"});
});

test("ordinary ZIP streams a >8 MiB search original and drops only the truncated image",async()=>{
  const {runExport}=require("../scripts/edge-harness.cjs");
  const original=require("./support/reader-archive-case.cjs").png(2048,1536);
  assert.ok(original.length>8*1024*1024);
  const raw={conversation_id:"big-media",current_node:"n",title:"Large image",mapping:{
    n:{parent:null,children:[],message:{id:"large",author:{role:"assistant"},
      content:{content_type:"text",parts:[`![large](${origin}big)\n\n![cut](${origin}short)\n\nend`]}}}}};
  const calls=[];
  const {zip}=await runExport(raw,{realZip:true,message(m){
    if(m.type!=="archive:image")return;
    calls.push([m.url,m.opts.credentials,m.opts.redirect,m.opts.referrerPolicy]);
    const data=m.url===origin+"big"?original:tiny;
    return new Response(data,{headers:{"Content-Type":"image/png","Content-Length":String(original.length)}});
  }});
  assert.deepEqual(calls,["big","short"].map(k=>[origin+k,"omit","error","no-referrer"]));
  const {files,paths,md,manifest}=await extract(zip);
  assert.equal(paths.length,1);
  assert.ok(files[paths[0]].equals(original));
  assert.deepEqual(targets(md),paths);
  assert.ok(md.includes("end")&&md.includes("cut")&&!md.includes(origin));
  assert.equal(manifest.warnings.length,1);
  const entries=await JSZip.loadAsync(zip);
  assert.equal(entries.file("conversation.md")._data.compression.magic,"\x08\x00");
  assert.equal(entries.file(paths[0])._data.compression.magic,"\x00\x00");
});

test("image service waits for each acknowledgement, cancels on disconnect and rejects other origins",async()=>{
  const {imageConnector}=require("../scripts/edge-harness.cjs");
  let signal,calls=0;
  const connect=imageConnector(async (_,options)=>{
    calls++;signal=options.signal;
    return new Response(new Uint8Array(700000));
  });
  const open=()=>connect({name:"archive:image"});
  const port=open(),received=[];
  port.onMessage.addListener(m=>received.push(m));
  port.postMessage({url:origin+"original"});
  await new Promise(setImmediate);
  assert.equal(received.length,1);
  assert.equal(received[0].data.length,262144);
  port.postMessage({next:196608});
  await new Promise(setImmediate);
  assert.equal(received.length,2);
  port.disconnect();
  await new Promise(setImmediate);
  assert.ok(signal.aborted);
  for(const url of ["https://outside.invalid/a","https://user@images.openai.com/a",origin+"a#fragment"]){
    const denied=open();
    const response=new Promise(resolve=>denied.onMessage.addListener(resolve));
    denied.postMessage({url});
    assert.ok((await response).error);
    denied.disconnect();
  }
  assert.equal(calls,1);
});

test("equivalent URLs in a card keep one original and cannot collide in the offscreen host",async()=>{
  let requests=0;
  const run=await capture({image:false,card:{code:"fixture()",fallbackMarkdown:"fallback",
    constants:{image_url:origin+"picture",thumbnail:"https://IMAGES.OPENAI.COM:443/picture"}},
    media:async url=>{if(url===origin+"picture"){requests++;return new Response(tiny);}},
    renderStatic:async()=>({body:"Safe caption",assets:[],missing:false})});
  const {refs,files}=await reader(run);
  assert.equal(requests,1);
  assert.equal(new Set(refs.a).size,1);
  assert.ok(files[refs.a[0]].equals(tiny));
});
