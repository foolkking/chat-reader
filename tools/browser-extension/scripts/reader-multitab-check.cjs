// Two normal extension content scripts in separate tabs. Both the fixture's
// ChatGPT hostname and its mock Reader resolve only to loopback.
const fs=require("node:fs"),path=require("node:path"),http=require("node:http"),cp=require("node:child_process");
const crypto=require("node:crypto"),assert=require("node:assert/strict"),{unzipSync}=require("../reader/vendor/fflate-0.8.3.js");
const temp=process.env.TEMP,repo=path.resolve(process.env.READER_MULTITAB_BASELINE||path.join(__dirname,".."));
assert.ok(temp&&(/^E:\\chat-reader-temp\\|^C:\\Users\\86182\\Desktop\\wkkk\\/i.test(temp)||
  process.env.CI==="true"&&path.resolve(temp)===path.resolve(process.env.RUNNER_TEMP||"not-a-temp-root")));
const out=fs.mkdtempSync(path.join(temp,"multitab-")),build=path.join(out,"extension");
const report={at:new Date().toISOString(),baseline:!!process.env.READER_MULTITAB_BASELINE,checks:[],errors:[],
  boundary:"Unpacked extension, two browser tabs and real local ZIP uploads. Synthetic source and Reader receipts."};
const hash=x=>crypto.createHash("sha256").update(x).digest("hex"),sourceKey=x=>hash("Reader source v1\0"+x);
const delay=ms=>new Promise(r=>setTimeout(r,ms));
async function until(label,read,ms=15000){
  const end=Date.now()+ms;while(Date.now()<end){const result=await read();if(result)return result;await delay(80);}
  throw Error("Timed out: "+label);
}
const check=(label,value)=>{assert.ok(value,label);report.checks.push(label);};
const sources=["synthetic-A","synthetic-B"],device=crypto.randomUUID(),transfers=new Map(),imports=new Map();
const native=process.argv.includes("--native");report.native=native;
const observed=Promise.withResolvers(),releaseA=Promise.withResolvers(),releaseB=Promise.withResolvers();
let browser,server,sourceServer,holdFirst=true,occupied=0,peak=0,widgetReady=false;
function tree(id){const result={conversation_id:id,title:id,current_node:"n2",mapping:{
  n1:{parent:null,children:["n2"],message:{id:"q-"+id,author:{role:"user"},content:{content_type:"text",parts:["Question "+id]}}},
  n2:{parent:"n1",children:[],message:{id:"a-"+id,author:{role:"assistant"},content:{content_type:"text",parts:["Answer "+id]}}}
}};if(native&&id===sources[0]){
  const answer=result.mapping.n2.message,marker="\uE200viz\uE201";
  answer.content.parts[0]+="\n\n"+marker;
  answer.metadata={content_references:[{category:"learning_block",matched_text:marker,data:{matched_type:"TIDE",content_type:"canonical_formula",content:"h=1"}}]};
}return result;}
async function reader(req,res){
  const json=value=>{res.setHeader("Content-Type","application/json");res.end(JSON.stringify(value));};
  const [kind,key,part]=req.url.split("?")[0].replace("/api/extension/v1/","").split("/");
  if(kind==="capabilities"){
    if(holdFirst){holdFirst=false;observed.resolve(true);await releaseA.promise;}
    return json({protocol:1,import_profile:"reader-chat-v1",capture:true,resumable_capture:true});
  }
  if(kind==="requests")return json({id:transfers.get(key)?.iid||null});
  if(kind==="imports"){
    const t=imports.get(key);assert.ok(t);
    if(part==="commit"){assert.equal(JSON.parse(await reqText(req)).receipt,t.receipt);t.commits++;return json({id:key});}
    return json(t.commits?{id:key,status:"committed",conversation_id:t.cid,result:{version:1,action:"created",completeness:"complete"}}:
      {id:key,status:"previewed",review:{action:"new",partial:false,live_share:false,receipt:t.receipt,source_key:sourceKey(t.source),project_id:null}});
  }
  assert.equal(kind,"transfers");
  if(!part){
    assert.ok(!transfers.has(key));const binding=JSON.parse(await reqText(req));
    transfers.set(key,{binding,bytes:Buffer.alloc(0),commits:0,receipt:crypto.randomUUID(),cid:crypto.randomUUID()});
    peak=Math.max(peak,++occupied);return json({size:binding.size,offset:0,chunk_bytes:1024*1024});
  }
  const t=transfers.get(key);assert.ok(t);
  if(part==="chunks"){
    const payload=await reqBytes(req);
    const fields=await new Response(payload,{headers:{"Content-Type":req.headers["content-type"]}}).formData();
    const chunk=Buffer.from(await fields.get("chunk").arrayBuffer());
    assert.equal(Number(fields.get("offset")),t.bytes.length);assert.equal(fields.get("sha256"),hash(chunk));
    t.bytes=Buffer.concat([t.bytes,chunk]);
    if(transfers.size===1)await releaseB.promise;
    return json({offset:t.bytes.length,size:t.binding.size});
  }
  assert.equal(part,"finish");assert.equal(t.binding.size,t.bytes.length);assert.equal(t.binding.sha256,hash(t.bytes));
  const files=unzipSync(t.bytes),manifest=JSON.parse(Buffer.from(files["manifest.json"]));
  t.source=manifest.source_id;assert.ok(sources.includes(t.source));assert.equal(manifest.partial,false);
  const rows=Buffer.from(files["reader/source.jsonl"]).toString().trim().split("\n").map(JSON.parse);
  const body=Buffer.from(files["conversation.md"]);
  assert.deepEqual(rows.map(r=>r.id),["q-"+t.source,"a-"+t.source]);
  const texts=rows.map(r=>body.subarray(r.offset,r.offset+r.bytes).toString());
  if(native&&t.source===sources[0]){
    assert.equal(texts[0],"Question "+t.source);assert.ok(texts[1].includes("Answer "+t.source));
    const [asset]=rows[1].assets;assert.match(asset,/\.png$/);assert.ok(texts[1].includes(asset));
    assert.equal(Buffer.from(files[asset]).readUInt32BE(0),0x89504e47);t.pngBytes=files[asset].length;assert.ok(t.pngBytes>100);
  }else assert.deepEqual(texts,["Question "+t.source,"Answer "+t.source]);
  assert.ok(!t.iid);t.iid=crypto.randomUUID();imports.set(t.iid,t);occupied--;return json({id:t.iid});
}
async function reqBytes(req){const chunks=[];for await(const v of req)chunks.push(v);return Buffer.concat(chunks);}
async function reqText(req){return (await reqBytes(req)).toString();}
async function mainButton(session){
  const {root}=await session.send("DOM.getDocument",{depth:-1,pierce:true});
  function find(n){
    if(n.nodeName==="BUTTON"&&n.attributes?.some((v,i,a)=>i%2===0&&v==="class"&&a[i+1]==="main"))return n;
    for(const child of [...(n.children||[]),...(n.shadowRoots||[])]){const button=find(child);if(button)return button;}
  }
  return find(root);
}
async function clickSave(client,url){
  const target=await until("source page target",async()=>{
    const {targetInfos}=await client.send("Target.getTargets");return targetInfos.find(t=>t.url===url&&t.type==="page");
  });
  const session=await client.connection().createSession(target);try{
    const button=await until("enabled save control",async()=>{const n=await mainButton(session);
      return n&&!n.attributes.includes("disabled")&&n;});
    const {model}=await session.send("DOM.getBoxModel",{backendNodeId:button.backendNodeId}),[x,y,X,, ,Y]=model.content;
    for(const type of ["mousePressed","mouseReleased"])await session.send("Input.dispatchMouseEvent",{type,x:(x+X)/2,y:(y+Y)/2,button:"left",clickCount:1});
  }finally{await session.detach();}
}
(async()=>{
  server=http.createServer((req,res)=>reader(req,res).catch(e=>{
    report.errors.push(e.message);res.writeHead(500);res.end("Fixture failed");
  }));
  await new Promise(ok=>server.listen(0,"127.0.0.1",ok));
  const origin="http://127.0.0.1:"+server.address().port;
  // Test-only ephemeral certificate, trusted solely by this disposable profile's SPKI pin.
  const keyPath=path.join(out,"fixture-key.pem"),certPath=path.join(out,"fixture-cert.pem"),conf=path.join(out,"openssl.cnf");
  fs.writeFileSync(conf,"[req]\ndistinguished_name = dn\n[dn]\n");
  cp.execFileSync("openssl",["req","-config",conf,"-x509","-newkey","rsa:2048","-nodes","-days","1","-subj","/CN=chatgpt.com",
    "-out",certPath,"-keyout",keyPath],{stdio:"ignore"});
  const privateKey=fs.readFileSync(keyPath),cert=fs.readFileSync(certPath);fs.unlinkSync(keyPath);
  const spki=crypto.createHash("sha256").update(crypto.createPublicKey(privateKey).export({type:"spki",format:"der"})).digest("base64");
  sourceServer=require("node:https").createServer({key:privateKey,cert},(req,res)=>{
    const p=req.url.split("?")[0],id=p.split("/").at(-1);
    if(p==="/fixture/widget-ready")return res.end(JSON.stringify(widgetReady));
    if(p==="/api/auth/session"){res.setHeader("Content-Type","application/json");return res.end(JSON.stringify({user:{id:"synthetic-user"},accessToken:"fixture"}));}
    if(sources.includes(id)&&p==="/backend-api/conversation/"+id){
      res.setHeader("Content-Type","application/json");return res.end(JSON.stringify(tree(id)));
    }
    if(sources.includes(id)&&p==="/c/"+id){res.setHeader("Content-Type","text/html; charset=utf-8");
      const paint=native&&id===sources[0]?`<script>document.addEventListener("visibilitychange",async()=>{
        if(!document.hidden&&await (await fetch("/fixture/widget-ready")).json()&&!document.hidden)
          document.querySelector("#fixture-widget").innerHTML='<div data-learning-block="true" data-conversation-learning-type="TIDE" style="width:320px;height:80px;background:#def">Tide graphic</div>';
      })</script>`:"";
      return res.end(`<!doctype html><meta charset=utf-8><script>const show=()=>{document.title=document.visibilityState};document.addEventListener("visibilitychange",show);show()</script><main data-current-node-id="n2"><article data-testid="conversation-turn-0"><div data-message-id="q-${id}" data-message-author-role="user"><p>Question ${id}</p></div></article><article data-testid="conversation-turn-1"><div data-message-id="a-${id}" data-message-author-role="assistant"><div class="markdown"><p>Answer ${id}</p></div><div id="fixture-widget" data-response-body="a-${id}"></div></div></article></main>${paint}`);
    }
    res.writeHead(404);res.end();
  });
  await new Promise(ok=>sourceServer.listen(0,"127.0.0.1",ok));
  cp.execFileSync(process.execPath,[path.join(repo,"scripts/package-reader.cjs"),origin,build]);
  process.env.PUPPETEER_TEST_EXPERIMENTAL_CHROME_FEATURES="true";
  const {default:puppeteer}=await import("puppeteer-core");
  const executablePath=process.env.READER_BROWSER||(process.platform==="win32"?
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe":"/usr/bin/google-chrome");
  browser=await puppeteer.launch({executablePath,pipe:true,defaultViewport:null,headless:true,userDataDir:path.join(out,"profile"),
    enableExtensions:true,targetFilter:t=>t.type()!=="page",ignoreDefaultArgs:["--disable-extensions","--enable-automation","--disable-renderer-backgrounding","--disable-background-timer-throttling","--disable-backgrounding-occluded-windows"],
    args:["--enable-unsafe-extension-debugging","--no-first-run","--disable-background-networking","--no-proxy-server",
      "--ignore-certificate-errors-spki-list="+spki,"--host-resolver-rules=MAP chatgpt.com 127.0.0.1:"+sourceServer.address().port+", MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"],
    waitForInitialPage:false});
  report.browser=await browser.version();
  const client=await browser.target().createCDPSession();await client.send("Extensions.loadUnpacked",{path:build});
  const worker=await (await browser.waitForTarget(t=>t.type()==="service_worker")).worker();
  await worker.evaluate(async({origin,device})=>{
    await ReaderClient.trust;await chrome.storage.local.set({device:{id:device,origin,user:"fixture-owner",refresh:"fixture"},
      destination:{device,project:null}});
    await chrome.storage.session.set({access:{origin,device,token:"fixture",until:Date.now()+300000}});
  },{origin,device});
  const urls=sources.map(id=>"https://chatgpt.com/c/"+id);
  const tabs=await worker.evaluate(async urls=>{const ids=[];for(const url of urls)ids.push((await chrome.tabs.create({url})).id);return ids;},urls);
  const jobs=()=>worker.evaluate(async()=>(await chrome.storage.local.get("jobs")).jobs||[]);
  const activate=id=>worker.evaluate(async id=>{await chrome.tabs.update(id,{active:true});},id);
  await activate(tabs[0]);await clickSave(client,urls[0]);
  await until("A admitted and held at Reader capabilities",()=>Promise.race([observed.promise,delay(30)]));
  await activate(tabs[1]);await clickSave(client,urls[1]);
  report.tabState=await worker.evaluate(async()=> (await chrome.tabs.query({url:"https://chatgpt.com/*"})).map(t=>({window:t.windowId,active:t.active,path:new URL(t.url).pathname})));
  await until("browser visibility change in the same window",async()=>{
    report.visibility=await worker.evaluate(async ids=>Promise.all(ids.map(async id=>(await chrome.tabs.get(id)).title)),tabs);
    return report.visibility.join(",")==="hidden,visible";
  },4000);
  check("A is hidden and B is visible in one window",new Set(report.tabState.map(t=>t.window)).size===1);
  await until("B uploads while A's source admission is waiting",()=>transfers.size===1,7000);
  check("B reaches the upload independently",(await jobs()).some(j=>j.sourceKey===sourceKey(sources[1])&&j.phase==="uploading"));
  releaseA.resolve();
  if(native){
    await until("A needs foreground only for its missing native widget",async()=>(await jobs()).some(j=>j.step?.stage==="native-wait"));
    releaseB.resolve();
    await until("B commits while A waits for its own widget",async()=>(await jobs()).some(j=>j.phase==="done"&&j.sourceKey===sourceKey(sources[1])));
    check("the missing native widget does not block the other source",transfers.size===1);
    widgetReady=true;await activate(tabs[0]);
  }else{
    await until("hidden A is sealed and queued",async()=>(await jobs()).some(j=>j.sourceKey===sourceKey(sources[0])&&j.phase==="upload-wait"&&j.packageReady));
    check("only one transfer starts while B holds the slot",transfers.size===1);
    await worker.evaluate(id=>chrome.tabs.remove(id),tabs[0]);releaseB.resolve();
  }
  const complete=await until("two distinct committed receipts",async()=>{const all=await jobs();
    return all.length===2&&all.every(j=>j.phase==="done")&&all;},30000);
  check("each source has exactly one commit and its own verified package and receipt",peak===1&&transfers.size===2&&new Set(complete.map(j=>j.cid)).size===2&&
    complete.every(j=>imports.get(j.iid)?.commits===1&&imports.get(j.iid)?.cid===j.cid&&j.sourceKey===sourceKey(imports.get(j.iid).source)));
  report.receipts=[...transfers.values()].map(t=>({source:t.source,bytes:t.bytes.length,pngBytes:t.pngBytes,chunksVerified:true,commitPosts:t.commits}));
  report.maxSimultaneousUploads=peak;assert.deepEqual(report.errors,[]);
})().catch(e=>{report.errors.push(e.stack);process.exitCode=1;}).finally(async()=>{
  releaseA.resolve();releaseB.resolve();await browser?.close();
  for(const s of [server,sourceServer])if(s?.listening){s.closeAllConnections();await new Promise(r=>s.close(r));}
  fs.writeFileSync(path.join(out,"result.json"),JSON.stringify(report,null,2));console.log(JSON.stringify(report,null,2));console.log(out);
});
