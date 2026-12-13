const test=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path"),os=require("node:os"),cp=require("node:child_process");
require("../reader/static-capture.js");
const Fast=require("../extension/fast-text.js");
const Render=require("../extension/dil-render.js");
const pixel=()=>Uint8Array.from(Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jPdsAAAAASUVORK5CYII=","base64")).buffer;
const row={id:"synthetic-card",dil:{code:"secret-program",fallbackMarkdown:"Safe fallback",constants:{value:17},privateUnknown:"not-an-input"},contentReferences:[]};
const render=async()=>({parts:[{kind:"card",md:"Value **17**",png:pixel()}],missing:false});
test("card progress is observable before rendering finishes and persists through the real save wire",async()=>{
 const {capture}=require("./support/reader-wire.cjs");
 for(const options of [{},{batch:true},{excerptCount:2,hostExtended:true}]){
   const run=await capture({image:false,text:"Question",card:row.dil,...options,
     renderStatic:(m,opts)=>ReaderStatic.capture(m,{...opts,render:async(_,r)=>{
       r.progress({stage:"card-render",done:0,total:2,code:"private",title:"private"});
       r.progress({stage:"card-render",done:1,total:2});
       r.progress({stage:"card-states"});r.progress({stage:"done",done:1});
       await new Promise(resolve=>setImmediate(resolve));return render();
     }})});
   for(const stage of ["card-text","card-render","card-states","package","upload"]){
     assert(run.steps.some(p=>p.stage===stage),stage+" must reach the source UI");
     assert(run.journals.some(jobs=>jobs.some(j=>j.step?.stage===stage)),stage+" must reach batch/library rows");
   }
   assert(run.steps.some(p=>p.stage==="card-render"&&p.done===1&&p.total===2));
   assert(!run.steps.some(p=>p.stage==="done"||Object.hasOwn(p,"title")||Object.hasOwn(p,"code")));
   assert.equal(run.jobs[0].phase,options.excerptCount?"append-ready":"received","raster/ZIP/upload is not committed");
 }
});
test("static save retains PNG and searchable text, not compiled input; stable paths do not depend on canvas bytes",async()=>{
 const saved=[];const result=await ReaderStatic.capture(row,{store:async(p,b)=>saved.push([p,b]),render:async(input,options)=>{
   assert(!("privateUnknown" in input));assert(!("fallbackMarkdown" in input));assert.equal(options.textOnly,false);return render();}});
 assert.equal(result.missing,false);assert.equal(saved.length,1);assert.equal(result.bytes,saved[0][1].byteLength);
 assert.deepEqual(result.assets,result.images);assert.match(result.body,/!\[Interactive card\]\(assets\/[a-f0-9]{20}-interaction-1\.png\)/);
 assert.match(result.body,/Value \*\*17\*\*/);assert.doesNotMatch(result.body,/secret-program|model_dil/);
 assert.deepEqual((await ReaderStatic.capture(row,{store:async()=>{},render})).assets,result.assets);
});
test("ordinary navigation/text rows do not invoke the static renderer",async()=>{
 assert.equal(await ReaderStatic.capture({id:"plain"},{render:()=>{throw Error("must not run");}}),null);
});
test("a failed renderer preserves fallback and signals an incomplete interaction",async()=>{
 const result=await ReaderStatic.capture(row,{render:async()=>{throw Error("bad compiled code");},store:()=>assert.fail()});
 assert.equal(result.body,"Safe fallback");assert(result.missing);assert.deepEqual(result.assets,[]);
});
test("text-only captures keep recovered dynamic text without requiring a PNG",async()=>{
 const result=await ReaderStatic.capture(row,{textOnly:true,render:async(_,opts)=>{
   assert(opts.textOnly);return {parts:[{kind:"card",md:"Computed value 17"}],missing:false};},store:()=>assert.fail()});
 assert.equal(result.body,"Computed value 17");assert.equal(result.missing,false);assert.equal(result.bytes,0);
});
test("invalid/oversized PNG does not become an asset or a false success",async()=>{
 const tooLarge=pixel();new DataView(tooLarge).setUint32(16,100000);
 for(const png of [new ArrayBuffer(3),tooLarge]){
   const result=await ReaderStatic.capture(row,{render:async()=>({parts:[{kind:"card",md:"Preserved",png}]}),store:()=>assert.fail()});
   assert(result.missing);assert.match(result.body,/Preserved/);assert.deepEqual(result.assets,[]);
 }
});
test("failed OPFS writes and branch cancellation are not swallowed as render fallbacks",async()=>{
 await assert.rejects(ReaderStatic.capture(row,{render,store:async()=>{throw Object.assign(Error("quota"),{name:"QuotaExceededError"});}}),{name:"QuotaExceededError"});
 const controller=new AbortController();
 await assert.rejects(ReaderStatic.capture(row,{signal:controller.signal,render:async()=>{controller.abort();return render();},store:()=>assert.fail()}),{name:"AbortError"});
 let changed=false;
 await assert.rejects(ReaderStatic.capture(row,{check:()=>{if(changed)throw Error("branch-changed");},
   render:async()=>{changed=true;throw Error("render-failed");},store:()=>assert.fail()}),/branch-changed/);
});
test("compiler-only messages remain in the full and lightweight source indexes",()=>{
 const message={id:"compiled-only",author:{role:"assistant"},content:{content_type:"text",parts:[]},metadata:{model_dil_v2:{code:"DIL.render('visible')"}}};
 const parsed=Fast.records([message]);assert.equal(parsed.messages.length,1);assert.equal(parsed.messages[0].id,message.id);
 assert.equal(parsed.messages[0].dil.code,message.metadata.model_dil_v2.code);
 assert.equal(Fast.navigationHint(message),undefined); // ambiguous falls back to the canonical converter
});
test("private package includes a non-web-accessible, no-network opaque sandbox, without generic host privileges",()=>{
 const out=path.join(fs.mkdtempSync(path.join(os.tmpdir(),"reader-static-contract-")),"extension");
 const p=cp.spawnSync(process.execPath,[path.join(__dirname,"../scripts/package-reader.cjs"),"https://reader.example.test",out],{encoding:"utf8"});
 assert.equal(p.status,0,p.stderr);
 const m=JSON.parse(fs.readFileSync(path.join(out,"manifest.json")));
 assert.deepEqual(m.sandbox.pages,["static-sandbox.html"]);
 assert.match(m.content_security_policy.sandbox,/connect-src 'none'/);
 assert.match(m.content_security_policy.sandbox,/sandbox allow-scripts;/);
 assert(!m.content_security_policy.sandbox.includes("allow-same-origin"));
 assert(!m.content_security_policy.extension_pages.includes("unsafe-eval"));
 assert.deepEqual(m.web_accessible_resources[0].resources,["frame.html"]);
 assert.deepEqual(m.host_permissions,["https://reader.example.test/*","https://chatgpt.com/*","https://images.openai.com/*"]);
 assert.match(m.content_security_policy.extension_pages,/https:\/\/images\.openai\.com$/);
 assert(!m.content_scripts.flatMap(s=>s.js).some(s=>/static-capture|static-sandbox|dil-render/.test(s)));
 for(const file of ["static-capture.js","static-sandbox.html","static-sandbox.js","dil-render.js"])assert(fs.existsSync(path.join(out,file)));
});
test("original ZIP component text, recovered words and alternate block structure are preserved",()=>{
 const {cases}=require("./support/reader-card-cases.cjs"),exec=(code,scope)=>require("node:vm").runInNewContext(code,scope,{timeout:1000});
 for(const item of cases.filter(c=>!c.image)){
   let md;
   try{const tree=Render.evaluate(item.dil,exec);md=Render.toMarkdown(tree)+"\n"+Render.stateVariants(item.dil,exec).map(v=>v.md).join("\n");}
   catch{const r=Render.rescued(item.dil);assert(r,item.name);md=Render.toMarkdown(r.tree)+"\n"+r.words.join("\n");}
   const plain=s=>s.replace(/\\([*_\[\]$#])/g,'$1').replace(/[·\s]+/g,' ');
   for(const word of item.words)assert(plain(md).includes(plain(word)),item.name+": "+word);
   if(item.name==="alternate-structure")assert.equal((md.match(/^\$\$/gm)||[]).length,4,"two complete formulas, not line-based deduplication");
 }
});
test("ZIP card resources include original charts/files, quoted spaces and parentheses, never template guesses",()=>{
 const out=Fast.cardResources({dil:{constants:{chart:"sandbox:/mnt/data/chart%20(1).png",data:"sandbox:/mnt/data/data.csv",image_url:"https://images.openai.com/example"},
   code:'const invented="sandbox:/mnt/data/${i}.png";'}});
 assert.deepEqual(out,[{src:"https://images.openai.com/example",ref:"https://images.openai.com/example",url:true,image:true},
   {src:"sandbox:/mnt/data/chart%20(1).png",ref:"/mnt/data/chart (1).png",sandbox:true,name:"chart (1).png",image:true},
   {src:"sandbox:/mnt/data/data.csv",ref:"/mnt/data/data.csv",sandbox:true,name:"data.csv",image:false}]);
});
test("single/append/batch image preparation binds originals before drawing, counts once and keeps credentials private",async()=>{
 const {capture}=require("./support/reader-wire.cjs"),{unzipSync}=require("../reader/vendor/fflate-0.8.3.js");
 const image=Buffer.from(pixel()),url="https://images.openai.com/synthetic-card";
 const card={code:"DIL.render('Synthetic card')",constants:{image_url:url,chart:"sandbox:/mnt/data/plot.png"},fallbackMarkdown:`![Search](${url})`};
 for(const options of [{},{excerptCount:2,hostExtended:true},{batch:true},{textOnly:true}]){
   const downloads=[];
   const run=await capture({image:false,text:"Question",card,...options,media:async(input,opts,side)=>{
     if(input===url){assert.equal(side,"host");assert.equal(opts.credentials,"omit");assert.equal(opts.redirect,"error");assert.equal(opts.referrerPolicy,"no-referrer");assert(!opts.headers);downloads.push(input);return new Response(image,{headers:{"Content-Type":"image/png","Content-Length":String(image.length)}});}
     if(input.startsWith("https://chatgpt.com/backend-api/conversation/")&&input.includes("/interpreter/download"))return Response.json({download_url:"https://files.oaiusercontent.com/synthetic-plot"});
     if(input==="https://files.oaiusercontent.com/synthetic-plot"){assert.equal(side,"source");assert.equal(opts.credentials,"omit");assert.deepEqual(Object.keys(opts.headers),[]);downloads.push(input);return new Response(image,{headers:{"Content-Type":"image/png","Content-Length":String(image.length)}});}
   },renderStatic:async(m,opts)=>{
     assert.equal(opts.pictures.length,options.textOnly?0:2);
     for(const [,path] of opts.pictures)assert.deepEqual(Buffer.from(await (await opts.readImage(path)).arrayBuffer()),image);
     return ReaderStatic.capture(m,{...opts,pictures:[],render:async()=>({parts:[{kind:"card",png:pixel(),md:`Original picture ![Search](${url})\n\n![Chart](sandbox:/mnt/data/plot.png)`}]})});
   }});
   const files=unzipSync(run.bytes),md=Buffer.from(files["conversation.md"]).toString(),manifest=JSON.parse(Buffer.from(files["manifest.json"]));
   assert.equal(manifest.partial,false);assert(!md.includes("https://images.openai.com"));assert(!md.includes("sandbox:"));
   assert.equal(downloads.length,options.textOnly?0:2);assert.equal(manifest.assets.length,options.textOnly?0:3);
   assert.equal(run.jobs[0].stats.filesSucceeded,options.textOnly?0:3);assert.equal(run.jobs[0].stats.assetBytes,options.textOnly?0:image.length*3);
   const rows=Buffer.from(files["reader/source.jsonl"]).toString().trim().split("\n").map(JSON.parse);
   assert.deepEqual(rows[0].assets,[]);assert.equal(rows[1].assets.length,options.textOnly?0:3);
 }
});
test("unavailable original card image marks this package partial without discarding recovered text",async()=>{
 const {capture}=require("./support/reader-wire.cjs");let fetched=0;
 const run=await capture({image:false,card:{...row.dil,constants:{image_url:"https://images.openai.com/gone"}},
   media:async(url,opts,side)=>{if(url==="https://images.openai.com/gone"){fetched++;assert.equal(side,"host");return new Response(null,{status:404});}},
   renderStatic:(m,opts)=>ReaderStatic.capture(m,{...opts,render})});
 assert.equal(fetched,1);assert.equal(run.finish.partial,true);assert.equal(run.finish.losses.files,1);
 assert.equal(run.jobs[0].stats.filesFailed,1);assert.equal(run.jobs[0].stats.filesSucceeded,1);
});
test("a truncated card-image stream retains measured bytes but never archives the incomplete original",async()=>{
 const {capture}=require("./support/reader-wire.cjs"),image=Buffer.from(pixel());
 const run=await capture({image:false,card:{...row.dil,constants:{image_url:"https://images.openai.com/truncated"}},
   media:async url=>url==="https://images.openai.com/truncated"?new Response(image,{headers:{"Content-Length":String(image.length+1)}}):null,
   renderStatic:(m,opts)=>ReaderStatic.capture(m,{...opts,render})});
 assert(run.finish.partial);assert.equal(run.finish.losses.files,1);assert.equal(run.jobs[0].stats.assetBytes,image.length*2);
 assert.equal(run.jobs[0].stats.filesFailed,1);assert.equal(run.jobs[0].stats.filesSucceeded,1);
 const files=require("../reader/vendor/fflate-0.8.3.js").unzipSync(run.bytes);
 assert.equal(JSON.parse(Buffer.from(files["manifest.json"])).assets.length,1);
 assert(!Object.keys(files).some(p=>p.includes("ui-image")));
 assert(run.steps.some(p=>p.stage==="asset"&&p.assetBytes===image.length));
});
test("real live-save/append wire stages the selected PNG, binds it to its message and measures bytes once",async()=>{
 const {capture}=require("./support/reader-wire.cjs"),fflate=require("../reader/vendor/fflate-0.8.3.js");
 for(const excerptCount of [0,2]){
   let calls=0;
   const run=await capture({image:false,text:"Question",excerptCount,hostExtended:true,card:row.dil,
     renderStatic:async(m,options)=>{calls++;return ReaderStatic.capture(m,{...options,render});}});
   const files=fflate.unzipSync(run.bytes),manifest=JSON.parse(Buffer.from(files["manifest.json"]));
   const index=Buffer.from(files["reader/source.jsonl"]).toString().trim().split("\n").map(JSON.parse);
   assert.equal(calls,1);assert.equal(manifest.partial,false);assert.equal(manifest.assets.length,1);
   assert.deepEqual(index[0].assets,[]);assert.equal(index[1].assets.length,1);
   assert.deepEqual(Buffer.from(files[index[1].assets[0]]),Buffer.from(pixel()));
   assert.equal(run.jobs[0].stats.assetBytes,Buffer.from(pixel()).byteLength);
   assert.equal(run.jobs[0].stats.filesSucceeded,1);assert.equal(run.trace.filter(x=>x==="static").length,1);
   assert.doesNotMatch(Buffer.from(files["conversation.md"]).toString(),/secret-program/);
 }
});
test("live text-only and failed capture finish coherently without silent missing pictures",async()=>{
 const {capture}=require("./support/reader-wire.cjs"),fflate=require("../reader/vendor/fflate-0.8.3.js");
 for(const mode of ["text-only","failure"]){
   const run=await capture({image:false,text:"Question",card:row.dil,textOnly:mode==="text-only",
     renderStatic:(m,options)=>ReaderStatic.capture(m,{...options,render:mode==="failure"?async()=>{throw Error("raster");}:render})});
   assert.equal(run.finish.partial,mode==="failure");
   assert.equal(run.finish.losses.interactions,mode==="failure"?1:0);
   const files=fflate.unzipSync(run.bytes);assert(!Object.keys(files).some(p=>p.endsWith(".png")));
 }
});
test("multi-megabyte card compiler input crosses the real runtime wire in bounded chunks, never as an archive member",async()=>{
 const {capture}=require("./support/reader-wire.cjs"),code="Compiled 🪐\n".repeat(220000),body="Recovered 潮汐 🪐\n".repeat(180000);
 const run=await capture({image:false,text:"Question",card:{...row.dil,code},
   renderStatic:async(m,options)=>{assert.equal(m.dil.code,code);return ReaderStatic.capture(m,{...options,render:async()=>({parts:[{kind:"md",md:body}]})});}});
 assert(run.trace.filter(op=>op==="static-data").length>30);assert.equal(run.trace.filter(op=>op==="static").length,1);
 const files=require("../reader/vendor/fflate-0.8.3.js").unzipSync(run.bytes);
 assert.deepEqual(Object.keys(files).filter(p=>!p.endsWith(".png")).sort(),["conversation.md","manifest.json","reader/source.jsonl"]);
 assert(Buffer.from(files["conversation.md"]).toString().includes(body.trim()));
});
test("native visualizations retain explicit identity and description rather than vanishing with a private marker",()=>{
 const ref={category:"learning_block",matched_text:"\uE200viz\uE201",data:{matched_type:"TIDE",content_type:"canonical_formula",content:"h=1"}};
 const m={id:"native",author:{role:"assistant"},content:{content_type:"text",parts:[ref.matched_text]},metadata:{content_references:[ref]}};
 const result=Fast.records([m]).messages[0];assert.match(result.md,/TIDE/);assert.match(result.md,/h=1/);
 assert.deepEqual(result.nativeWidgets,[{index:0,kind:"TIDE"}]);
});
test("a visible reference-only native answer survives source reading even when the API supplies no text parts",()=>{
 const ref={category:"learning_block",data:{widget_type:"learning_viz",matched_type:"TIDE",content_type:"placeholder"},
   matched_text:"Slide the tide gauge to compare water levels."};
 const message={id:"native-only",author:{role:"assistant"},recipient:"all",content:{content_type:"text",parts:[]},metadata:{content_references:[ref]}};
 const [row]=Fast.records([message],{allowEmpty:true}).messages;
 assert.ok(row,"the capture loop must receive the answer to look for its mounted image");
 assert.deepEqual(row.nativeWidgets,[{index:0,kind:"TIDE"}]);
 assert.match(row.md,/Slide the tide gauge/);assert.equal(row.mdEscaped,row.md);
 const inProse={...message,content:{content_type:"text",parts:[`Before\n\n${ref.matched_text}\n\nAfter`]}};
 const body=Fast.records([inProse]).messages[0].md;
 assert.equal(body.split(ref.matched_text).length,2,"keep the source's description once");
 assert.match(body,/Before[\s\S]*tide gauge[\s\S]*After/);
 assert.deepEqual(Fast.records([{...message,metadata:{...message.metadata,is_visually_hidden_from_conversation:true}}],{allowEmpty:true}).messages,[]);
});
test("source cancellation interrupts the in-flight static host operation instead of waiting for its deadline",async()=>{
 const {capture}=require("./support/reader-wire.cjs");let cancelled=false;
 await assert.rejects(capture({image:false,text:"Question",card:row.dil,cancelDuringStatic:true,
   renderStatic:async(m,{signal})=>new Promise((resolve,reject)=>{
     signal.addEventListener("abort",()=>{cancelled=true;reject(signal.reason);},{once:true});
   })}),/cancelled|closed|interrupted/i);
 assert(cancelled);
});
const nativeRef=kind=>({category:'learning_block',matched_text:'Native demonstration',data:{widget_type:'learning_viz',matched_type:kind,content_type:'placeholder',content:'Do not show this placeholder'}});
test('native images retain source positions, including equal descriptions, without fake attachment warnings',()=>{
  const refs=[nativeRef('TIDE'),nativeRef('WAVE')];
  const out=Fast.records([{id:'a',author:{role:'assistant'},content:{content_type:'text',parts:['Before\n\nNative demonstration\n\nBetween\n\nNative demonstration\n\nAfter']},metadata:{content_references:refs}}]).messages[0];
  assert.equal(out.needsAssets,false);assert.deepEqual(out.nativeWidgets,[{index:0,kind:'TIDE'},{index:1,kind:'WAVE'}]);
  assert.match(out.md,/Before[\s\S]*learning:0[\s\S]*Between[\s\S]*learning:1[\s\S]*After/);
  assert.equal((out.md.match(/learning:0/g)||[]).length,1);
  const body=Fast.nativePicture(Fast.nativePicture(out.md,0,'![Frame](assets/first.png)'),1,'[Interactive visualization unavailable]');
  assert.match(body,/Before[\s\S]*assets\/first.png[\s\S]*Between[\s\S]*unavailable[\s\S]*After/);
  assert.doesNotMatch(body,/learning:/);
});
test('native widget inside DIL has the same reference slot, not a false formula or blank standalone card',()=>{
  const dil={code:'DIL.render(__dil.jsx(__dil.Fragment,null,__dil.jsx("text",{},"Before"),__dil.jsx("__chatgptClientDefinedWidget",{invocationId:"v"}),__dil.jsx("text",{},"After")))',
    clientDefinedWidgets:{v:{refIndex:0}},contentReferences:[nativeRef('TIDE')]};
  const tree=Render.evaluate(dil,(code,scope)=>require('node:vm').runInNewContext(code,scope,{timeout:1000}));
  const parts=Render.segments(tree);assert(parts.every(p=>p.kind==='md'));
  const md=Render.toMarkdown(tree);assert.match(md,/Before[\s\S]*learning:0[\s\S]*After/);assert.doesNotMatch(md,/Do not show this placeholder|\$\$/);
});
test('legacy formula-only learning blocks keep their text and legacy Markdown never leaks native image slots',()=>{
  const formula={category:'learning_block',matched_text:'Ohms law',data:{widget_type:'learning_viz',content_type:'canonical_formula',content:'I = V/R'}};
  const message={id:'a',author:{role:'assistant'},content:{content_type:'text',parts:['Ohms law']},metadata:{content_references:[formula]}};
  const plain=Fast.records([message]).messages[0];assert.match(plain.md,/I = V\/R[\s\S]*Ohms law/);assert(!plain.nativeWidgets);
  const native=Fast.records([{...message,content:{content_type:'text',parts:['Native demonstration']},metadata:{content_references:[nativeRef('TIDE')]}}]);
  const output=Fast.markdown({...native,title:'Synthetic'},['a'],'https://chatgpt.com/c/synthetic');
  assert.doesNotMatch(output,/learning:/);assert.match(output,/Interactive visualization unavailable/);
});
test('real single, selected append and current-page batch wires preserve PNG position, ownership and restore before finish',async()=>{
  const {capture}=require('./support/reader-wire.cjs'),{unzipSync}=require('../reader/vendor/fflate-0.8.3.js');
  const bytes=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jPdsAAAAASUVORK5CYII=','base64');
  for(const options of [{},{excerptCount:2,hostExtended:true},{batch:true},{textOnly:true}]){
    const run=await capture({image:false,text:'Question',answerText:'Before\n\nNative demonstration\n\nAfter',nativeRefs:[nativeRef('TIDE')],
      nativeCapture:async row=>{assert.equal(row.id,'a');return [{index:0,blob:new Blob([bytes],{type:'image/png'}),text:'Current tide 19',missing:false}];},...options});
    const files=unzipSync(run.bytes),md=Buffer.from(files['conversation.md']).toString(),manifest=JSON.parse(Buffer.from(files['manifest.json']));
    const rows=Buffer.from(files['reader/source.jsonl']).toString().trim().split('\n').map(JSON.parse);
    assert.equal(manifest.partial,false);assert.doesNotMatch(md,/learning:|unavailable/);
    if(options.textOnly){assert.equal(manifest.assets.length,0);assert(!run.trace.includes('native-open'));}
    else{
      assert.equal(manifest.assets.length,1);assert.deepEqual(Buffer.from(files[rows[1].assets[0]]),bytes);
      assert.deepEqual(rows[0].assets,[]);assert.match(md,/Before[\s\S]*!\[Native interactive visualization\]\(assets\/[\s\S]*Current tide 19[\s\S]*After/);
      assert(run.trace.indexOf('native-restore')<run.trace.indexOf('finish'));
      assert.equal(run.jobs[0].stats.filesSucceeded,1);assert.equal(run.jobs[0].stats.assetBytes,bytes.length);
    }
  }
});
