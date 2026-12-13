// Reproduce normal Chrome offscreen/OOPIF behavior. Never attach a debugger to
// the host renderer or turn off IsolateSandboxedIframes to make layout work.
const fs=require('node:fs'),path=require('node:path'),cp=require('node:child_process'),assert=require('node:assert/strict');
const {unzipSync}=require('../reader/vendor/fflate-0.8.3.js');
const temp=process.env.TEMP||process.env.RUNNER_TEMP;
assert(temp&&(/^E:\\chat-reader-temp\\|^C:\\Users\\86182\\Desktop\\wkkk\\/i.test(temp)||
  process.env.CI==='true'&&path.resolve(temp)===path.resolve(process.env.RUNNER_TEMP||'not-approved')),'Use an approved task temp directory');
const repo=path.resolve(process.env.READER_OFFSCREEN_BASELINE||path.join(__dirname,'..'));
const out=fs.mkdtempSync(path.join(temp,'offscreen-cards-')),build=path.join(out,'extension');
const report={at:new Date().toISOString(),checks:[],errors:[],hostDebugger:false,
  boundary:'Synthetic unpacked extension and real offscreen raster/OPFS; local upload-wire test receipts, not personal ChatGPT acceptance or production committed'};
const check=(name,pass)=>{report.checks.push({name,pass:!!pass});assert(pass,name);};
let browser,server,requests=0;
(async()=>{
  cp.execFileSync(process.execPath,[path.join(repo,'scripts/package-reader.cjs'),'https://reader.example.test',build]);
  // Test-only, private runtime bridge. Neither this code nor its entry point is shipped.
  fs.appendFileSync(path.join(build,'host.html'),'<script src="offscreen-test.js"></script>');
  fs.writeFileSync(path.join(build,'offscreen-test.js'),`chrome.runtime.onMessage.addListener((m,s,reply)=>{
    if(s.id!==chrome.runtime.id||m.kind!=='offscreen-test')return;
    (async()=>{
      if(m.op==='raster'){
        const r=await ReaderStaticRaster.draw(m.packet);return {bytes:r.png.byteLength,incomplete:r.incomplete};
      }
      if(m.op==='pixels'){
        const img=await createImageBitmap(new Blob([Uint8Array.from(m.bytes)],{type:'image/png'}));
        try{const c=new OffscreenCanvas(img.width,img.height),g=c.getContext('2d');g.drawImage(img,0,0);
          return {pixel:Array.from(g.getImageData(4,4,1,1).data)};
        }finally{img.close();}
      }
      const saved=[],steps=[],control=new AbortController();let timer;
      if(m.cancel)timer=setTimeout(()=>control.abort(),80);
      const started=performance.now();
      try{
        const value=await ReaderStatic.capture(m.row,{textOnly:!!m.textOnly,signal:control.signal,progress:p=>steps.push(p),
          store:async(p,b)=>saved.push({path:p,bytes:Array.from(b)})});
        return {value,saved,steps,ms:performance.now()-started};
      }catch(e){return {error:e.name,ms:performance.now()-started};}
      finally{clearTimeout(timer);}
    })().then(async r=>{
      // Await cancellation cleanup microtasks before counting owned frames.
      await new Promise(ok=>setTimeout(ok,0));
      reply({...r,frames:document.querySelectorAll('iframe[data-reader-static],iframe[data-reader-raster]').length});
    },e=>reply({error:e.name}));return true;
  });`);
  server=require('node:http').createServer((req,res)=>{requests++;res.end('Synthetic egress probe');});
  await new Promise(ok=>server.listen(0,'127.0.0.1',ok));
  const probe='http://127.0.0.1:'+server.address().port+'/forbidden';
  // Puppeteer's default disabledFeatures historically masked this failure.
  // Explicitly opt out of that override AND require isolation in launch args.
  process.env.PUPPETEER_TEST_EXPERIMENTAL_CHROME_FEATURES='true';
  const {default:puppeteer}=await import(require('node:url').pathToFileURL(require.resolve('puppeteer-core')));
  const executable=process.env.READER_BROWSER|| (process.platform==='win32'?'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe':'/usr/bin/google-chrome');
  browser=await puppeteer.launch({executablePath:executable,headless:process.platform!=='win32',pipe:true,enableExtensions:true,userDataDir:path.join(out,'profile'),
    ignoreDefaultArgs:['--disable-extensions','--disable-renderer-backgrounding','--disable-background-timer-throttling','--disable-backgrounding-occluded-windows'],
    args:['--no-first-run','--window-position=-2400,0','--enable-unsafe-extension-debugging','--enable-features=IsolateSandboxedIframes']});
  report.browser=await browser.version();
  const args=browser.process().spawnargs;report.featureArgs=args.filter(a=>a.startsWith('--enable-features=')||a.startsWith('--disable-features='));
  check('normal sandbox iframe isolation is enabled, not bypassed',!args.some(a=>a.startsWith('--disable-features=')&&a.includes('IsolateSandboxedIframes'))&&
    args.some(a=>a.startsWith('--enable-features=')&&a.includes('IsolateSandboxedIframes'))&&!args.includes('--no-sandbox'));
  await (await browser.target().createCDPSession()).send('Extensions.loadUnpacked',{path:build});
  const target=await browser.waitForTarget(t=>t.type()==='service_worker'),worker=await target.worker();
  const run=packet=>worker.evaluate(m=>chrome.runtime.sendMessage({kind:'offscreen-test',...m}),packet);
  await worker.evaluate(()=>chrome.offscreen.createDocument({url:'host.html',reasons:['BLOBS','IFRAME_SCRIPTING','WORKERS'],justification:'Synthetic normal-isolation card regression'}));
  const code='DIL.render(__dil.jsx("card",{},__dil.jsx("title",{},"离屏卡片 42"),__dil.jsx("text",{},"Searchable final words")))';
  const row={id:'synthetic-offscreen',dil:{code}};
  const first=await run({row});
  check('real offscreen capture creates a PNG with normal isolation',first.saved?.length===1&&!first.value.missing&&first.saved[0].bytes.length>1000);
  check('searchable text and numeric rendering stages survive',first.value.body.includes('Searchable final words')&&first.steps.some(p=>p.stage==='card-render'&&p.done===1));
  check('both rendering frames are released',first.frames===0);
  report.raster={bytes:first.value.bytes,ms:first.ms};
  const {capture}=require('../tests/support/reader-wire.cjs');report.uploads=[];
  for(const mode of ['single','append','batch','text-only']){
    const result=await capture({image:false,text:'Question',card:row.dil,
      ...(mode==='append'?{excerptCount:2,hostExtended:true}:mode==='batch'?{batch:true}:mode==='text-only'?{textOnly:true}:{}),
      renderStatic:async(source,options)=>{
        const r=await run({row:source,textOnly:options.textOnly});assert(!r.error);
        for(const step of r.steps)options.progress(step);
        for(const asset of r.saved)await options.store(asset.path,Uint8Array.from(asset.bytes));
        return r.value;
      }});
    const files=unzipSync(result.bytes),manifest=JSON.parse(Buffer.from(files['manifest.json']));
    const rows=Buffer.from(files['reader/source.jsonl']).toString().trim().split('\n').map(JSON.parse);
    const images=Object.keys(files).filter(k=>k.endsWith('.png'));
    check(mode+': uploaded archive retains the raster bytes and message ownership',!manifest.partial&&images.length===(mode==='text-only'?0:1)&&
      rows[1].assets.length===images.length&&(mode==='text-only'||Buffer.from(files[images[0]]).equals(Buffer.from(first.saved[0].bytes))));
    report.uploads.push({mode,images:images.length,bytes:result.bytes.length,phase:result.jobs[0].phase});
  }
  const many=await run({row:{...row,dil:{code:'const h=__dil.jsx;DIL.render(h(__dil.Fragment,null,...Array.from({length:12},(_,i)=>h("card",{},h("text",{},"Card "+i)))))'}}});
  check('all twelve card segments complete without lost frames or assets',many.saved?.length===12&&!many.value.missing&&many.frames===0);
  const app=await run({row:{id:'app',dil:{code:'DIL.render(__dil.jsx("__chatgptClientDefinedWidget",{invocationId:"demo"}))',clientDefinedWidgets:{demo:{refIndex:0}}},
    contentReferences:[{data:{widget_type:'app_block',content:'<h2>Static app 标题</h2><p>Final app words</p>'}}]}});
  check('script-free AppBlock also works offscreen',app.saved?.length===1&&app.value.body.includes('Final app words')&&!app.value.missing);
  const styled=await run({row:{id:'styled-app',dil:{code:'DIL.render(__dil.jsx("__chatgptClientDefinedWidget",{invocationId:"demo"}))',clientDefinedWidgets:{demo:{refIndex:0}}},
    contentReferences:[{data:{widget_type:'app_block',content:'<!doctype html><html><head><style>body.demo {background:#168879;min-height:120px}</style></head><body class="demo" style="padding:20px"><h2>Styled app</h2></body></html>'}}]}});
  const styledPixels=styled.saved?.[0]&&await run({op:'pixels',bytes:styled.saved[0].bytes});
  check('static AppBlock preserves body classes, selectors and background',!styled.value?.missing&&styledPixels?.pixel.join(',')==='22,136,121,255');
  const malicious=await run({op:'raster',packet:{kind:'app',html:`<style>@import url('${probe}');</style><h2>Safe retained</h2><script>fetch('${probe}')</script><img src="${probe}" onerror="fetch('${probe}')"><iframe src="${probe}"></iframe><meta http-equiv="refresh" content="0;url=${probe}"><svg onload="while(true){}"><text>Retained</text></svg>`}});
  check('static layout has no script/network privilege and reports stripped content',malicious.bytes>100&&malicious.incomplete&&requests===0);
  const cancelled=await run({cancel:true,row:{...row,dil:{code:'while(true){}'}}});
  check('cancellation remains bounded and releases all frames',cancelled.error==='AbortError'&&cancelled.ms<1500&&cancelled.frames===0);
  await worker.evaluate(()=>chrome.offscreen.closeDocument());
})().catch(e=>{report.errors.push(e.stack);process.exitCode=1;}).finally(async()=>{
  await browser?.close();await new Promise(ok=>server?server.close(ok):ok());
  fs.writeFileSync(path.join(out,'result.json'),JSON.stringify(report,null,2));console.log(JSON.stringify(report,null,2));console.log(out);
});
