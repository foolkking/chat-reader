const test=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {JSDOM}=require("jsdom"),root=path.resolve(__dirname,"..");
function fixture(){
  const dom=new JSDOM("<main></main>",{url:"https://chatgpt.com/c/synthetic-files",runScripts:"outside-only"});
  const w=dom.window;
  for(const name of ["extension/locales/en.js","extension/i18n.js","extension/fast-text.js","extension/source-dom.js","reader/page-index.js","reader/attachment-actions.js"])
    w.eval(fs.readFileSync(path.join(root,name),"utf8"));
  return w;
}
test("attachment metadata retains measured bytes, including zero, but never invents unknown sizes",()=>{
  const w=fixture();try{
    const raw={author:{role:"user"},content:{parts:[]},metadata:{attachments:[
      {id:"file-a",name:"data.csv",size:2048},{id:"file-b",name:"empty.txt",size:0},{id:"file-c",name:"unknown.pdf"}
    ]}};
    const files=w.ReaderPageIndex.assetFiles(w.FastTextExporter.assetsOf(raw));
    assert.deepEqual(Array.from(files,x=>x.size),[2048,0,undefined]);
    assert.deepEqual(Array.from(w.ReaderPageIndex.metadata({id:"m",role:"user",files}).files,x=>x.size),[2048,0,undefined]);
  }finally{w.close();}
});
test("generated source links and card files are indexed only on demand, with stable duplicate-name identities",()=>{
  const w=fixture();try{
    const raw={id:"m",author:{role:"assistant"},content:{parts:[
      '[Report](sandbox:/mnt/data/report%20(final).pdf)\n[Again](sandbox:/mnt/data/report%20(final).pdf)\n[Other](sandbox:/mnt/data/other/report%20(final).pdf)\n`[code](sandbox:/mnt/data/ignore.txt)`\n```md\n[fenced](sandbox:/mnt/data/ignore2.txt)\n```'
    ]}};
    assert.equal(w.FastTextExporter.navigationHint(raw).hasFiles,true);
    const files=w.ReaderAttachments.list(raw);assert.equal(files.length,2);
    assert.deepEqual(Array.from(files,f=>[f.name,f.occurrence,f.download.ref]),[
      ["report (final).pdf",0,"/mnt/data/report (final).pdf"],["report (final).pdf",1,"/mnt/data/other/report (final).pdf"]]);
    assert.ok(files.every(f=>f.size===undefined));
    raw.metadata={model_dil_v2:{code:'const p="sandbox:/mnt/data/card.csv"',fallbackMarkdown:"Card"}};
    assert.equal(w.ReaderAttachments.list(raw).at(-1).name,"card.csv");
    raw.content.parts=['[bad](sandbox:/mnt/data/../outside.txt)'];delete raw.metadata;
    assert.equal(w.ReaderAttachments.list(raw).length,0);
  }finally{w.close();}
});
test("known image bytes survive attachment deduplication and unsafe byte counts stay unknown",()=>{
  const w=fixture();try{
    const raw={author:{role:"user"},content:{parts:[{asset_pointer:"file-service://file-img"}]},metadata:{attachments:[{id:"file-img",name:"image.png",size:4096}]}};
    assert.equal(w.ReaderAttachments.list(raw)[0].size,4096);
    const a=w.ReaderAttachments;
    for(const n of [null,undefined,-1,1.5,NaN,Infinity,"100",Number.MAX_SAFE_INTEGER+1])assert.equal(a.formatSize(n),"");
    assert.equal(a.formatSize(0),"0 B");assert.equal(a.formatSize(2048),"2.0 KiB");
  }finally{w.close();}
});
test("static cards are not files unless their source or constants contain a generated-file candidate",()=>{
  const w=fixture();try{
    const raw={id:"m",author:{role:"assistant"},content:{parts:["program"]},metadata:{model_dil_v2:{fallbackMarkdown:"## Static",code:"const label='Chart'"}}};
    assert.equal(w.FastTextExporter.navigationHint(raw).hasFiles,false);
    raw.metadata.model_dil_v2.code="const file='sandbox:/mnt/data/card.csv'";
    assert.equal(w.FastTextExporter.navigationHint(raw).hasFiles,true);
    assert.equal(w.ReaderAttachments.list(raw)[0].download.ref,"/mnt/data/card.csv");
    raw.metadata.model_dil_v2.code="const file=constants.file";
    raw.metadata.model_dil_v2.constants={file:"sandbox:/mnt/data/from-constant.csv"};
    assert.equal(w.FastTextExporter.navigationHint(raw).hasFiles,true);
    assert.equal(w.ReaderAttachments.list(raw)[0].download.ref,"/mnt/data/from-constant.csv");
    assert.equal(w.ReaderAttachments.sessionIdentity({accessToken:"synthetic"}),null);
    assert.notEqual(w.ReaderAttachments.sessionIdentity({user:{id:"u"},account:{id:"a"}}),w.ReaderAttachments.sessionIdentity({user:{id:"u"},account:{id:"b"}}));
  }finally{w.close();}
});
test("single download resolves fresh authorized metadata without fetching or buffering the file",async()=>{
  const w=fixture();try{
    const a=w.ReaderAttachments,requests=[],ctl=new AbortController();let validated=0;
    const request=async(url,options)=>{requests.push({url,options});return Response.json(url==="/api/auth/session"?{accessToken:"test-token"}:{download_url:"https://files.oaiusercontent.com/file?signature=synthetic"});};
    const value=await a.resolve({file:{name:"report.pdf",download:{kind:"file",ref:"file-test"}},messageId:"m",conversationId:"chat",request,signal:ctl.signal,validateSession:s=>{assert.equal(s.accessToken,"test-token");validated++;}});
    assert.equal(value.filename,"report.pdf");assert.equal(validated,1);assert.equal(requests.length,2);
    assert.equal(requests[1].url,"/backend-api/files/download/file-test?conversation_id=chat&inline=false");
    assert.equal(requests[1].options.headers.Authorization,"Bearer test-token");
    assert.ok(requests.every(r=>r.url.startsWith("/")),"no binary fetch / bearer forwarding");
    requests.length=0;
    await a.resolve({file:{name:"card.csv",download:{kind:"sandbox",ref:"/mnt/data/card.csv"}},messageId:"answer",conversationId:"chat",request,signal:ctl.signal});
    assert.match(requests[1].url,/conversation\/chat\/interpreter\/download\?message_id=answer&sandbox_path=%2Fmnt%2Fdata%2Fcard.csv/);
  }finally{w.close();}
});
test("file metadata 404 uses existing fallback, and cancellation/account mismatch prevents download resolution",async()=>{
  const w=fixture();try{
    const a=w.ReaderAttachments,base={file:{name:"x",download:{kind:"file",ref:"file-x"}},messageId:"m",conversationId:"c"};
    const paths=[];
    const request=async path=>{paths.push(path);return path==="/api/auth/session"?Response.json({accessToken:"test"}):path.includes("files/download/")?new Response("",{status:404}):Response.json({download_url:"https://files.oaiusercontent.com/x"});};
    await a.resolve({...base,request});assert.equal(paths[2],"/backend-api/files/file-x/download");
    paths.length=0;await assert.rejects(a.resolve({...base,request,validateSession:()=>{throw Error("source-changed")}}),/source-changed/);assert.equal(paths.length,1);
    const ctl=new AbortController();ctl.abort();paths.length=0;await assert.rejects(a.resolve({...base,request,signal:ctl.signal}),/abort/i);assert.equal(paths.length,0);
    await assert.rejects(a.resolve({...base,request:async()=>new Response("",{status:401})}),/login/);
  }finally{w.close();}
});
test("download handoff rejects untrusted URLs and sanitizes filenames without losing extensions",()=>{
  const w=fixture();try{
    const a=w.ReaderAttachments;
    for(const url of ["javascript:alert(1)","data:text/plain,x","blob:https://chatgpt.com/x","http://files.oaiusercontent.com/x","https://oaiusercontent.com.evil.test/x","https://evil.test/x","https://chatgpt.com/api/auth/session","https://user:pass@files.oaiusercontent.com/x","https://files.oaiusercontent.com:444/x","https://files.oaiusercontent.com/x\n"])
      assert.throws(()=>a.downloadUrl(url),/unsafe-url/);
    assert.equal(a.downloadUrl("/backend-api/estuary/content?id=file-x"),"https://chatgpt.com/backend-api/estuary/content?id=file-x");
    assert.equal(a.filename("../../CON.pdf"),"_CON.pdf");assert.equal(a.filename("a\u202eb?.csv"),"a-b-.csv");assert.ok(a.filename("a".repeat(500)+".pdf").endsWith(".pdf"));
  }finally{w.close();}
});

test("workspace files share navigation, card and independent download identities",async()=>{
  const w=fixture();try{
    const a=w.ReaderAttachments,api=w.FastTextExporter,ref="/workspace/session/nested/output/report (2).zip";
    const raw={id:"answer",author:{role:"assistant"},content:{parts:["[ZIP](sandbox:"+ref.replace(" ","%20")+")"]}};
    assert.equal(api.navigationHint(raw).hasFiles,true);
    const [file]=a.list(raw);assert.equal(file.download.ref,ref);
    const calls=[];
    await a.resolve({file,messageId:"answer",conversationId:"chat",request:async url=>{
      calls.push(url);
      return Response.json(url==="/api/auth/session"?{accessToken:"synthetic"}:{download_url:"https://files.oaiusercontent.com/demo"});
    }});
    assert.equal(calls.length,2);
    const meta=new URL(calls[1],"https://chatgpt.com");
    assert.equal(meta.searchParams.get("message_id"),"answer");assert.equal(meta.searchParams.get("sandbox_path"),ref);
    raw.content.parts=["`[file](sandbox:/workspace/inline.zip)`\n~~~md\n[example](sandbox:/workspace/fenced.md)\n~~~"];
    assert.equal(api.navigationHint(raw).hasFiles,false);assert.equal(a.list(raw).length,0);
    raw.metadata={model_dil_v2:{code:"card()",constants:{data:"sandbox:/workspace/demo/chart.png"}}};
    assert.equal(a.list(raw)[0].download.ref,"/workspace/demo/chart.png");
    for(const path of ["/etc/file","/workspace-2/a","/workspace/","/workspace//x","/workspace/a/../b","/workspace/%2e%2e/x","/workspace/%252e%252e/x","/workspace/a%2F..%2Fx","/workspace/%00a","/workspace/a%5cb","/workspace/bad%zz"]){
      assert.equal(a.descriptor({kind:"sandbox",ref:path}),null);
      assert.deepEqual(Array.from(api.sandboxLinks("[bad](sandbox:"+path+")")),[]);
      assert.equal(api.cardResources({dil:{constants:{file:"sandbox:"+path}}}).length,0);
    }
  }finally{w.close();}
});
