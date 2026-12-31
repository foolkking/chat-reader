// Isolated CI profile, synthetic inputs only. Measure the shipped writer before
// downloading its output to a separate file for the independent Python reader.
const fs=require("node:fs"),path=require("node:path"),cp=require("node:child_process"),assert=require("node:assert/strict");
const temp=process.env.RUNNER_TEMP;
assert(process.env.CI==="true"&&temp&&path.isAbsolute(temp));
const out=fs.mkdtempSync(path.join(temp,"reader-staging-")),build=path.join(out,"extension");
const report={revision:process.env.GITHUB_SHA,attempt:process.env.GITHUB_RUN_ATTEMPT,started:new Date().toISOString()};
let browser;
(async()=>{
  cp.execFileSync(process.execPath,[path.join(__dirname,"package-reader.cjs"),"https://reader.example.test",build]);
  fs.writeFileSync(path.join(build,"probe.html"),'<script src="sha256.js"></script><script src="package.js"></script>');
  const {default:puppeteer}=await import("puppeteer-core");
  // chrome.downloads can use the profile's own destination independently of
  // Browser.setDownloadBehavior. Keep both inside this disposable workspace.
  const profile=path.join(out,"profile"),defaults=path.join(profile,"Default");
  fs.mkdirSync(defaults,{recursive:true});
  fs.mkdirSync(path.join(out,"Downloads"));
  fs.writeFileSync(path.join(defaults,"Preferences"),JSON.stringify({download:{default_directory:out,prompt_for_download:false}}));
  browser=await puppeteer.launch({executablePath:"/usr/bin/google-chrome",headless:true,pipe:true,enableExtensions:true,
    userDataDir:profile,env:{...process.env,HOME:out},protocolTimeout:15*60*1000,args:["--no-first-run","--enable-unsafe-extension-debugging"]});
  report.browser=await browser.version();
  const session=await browser.target().createCDPSession();
  await session.send("Browser.setDownloadBehavior",{behavior:"allow",downloadPath:out});
  const {id}=await session.send("Extensions.loadUnpacked",{path:build});
  const page=await browser.newPage();
  await page.goto(`chrome-extension://${id}/probe.html`);
  const started=performance.now();
  const attempt=require("node:crypto").randomUUID();
  report.package=await page.evaluate(async attempt=>{
    const root=await navigator.storage.getDirectory();
    const directory=await root.getDirectoryHandle(attempt,{create:true});
    const sizes=new Map();
    let live=0,peak=0,output=0,largest=0;
    const measured={
      async getFileHandle(name,options){
        const handle=await directory.getFileHandle(name,options);
        return {
          getFile:()=>handle.getFile(),
          async createWritable(){
            const stream=await handle.createWritable();
            return {close:()=>stream.close(),abort:()=>stream.abort(),async write(data){
              await stream.write(data);
              const bytes=data.size??data.byteLength;
              live+=bytes;peak=Math.max(peak,live);
              sizes.set(name,(sizes.get(name)||0)+bytes);
              if(name==="import.zip")output+=bytes;
              else largest=Math.max(largest,sizes.get(name));
            }};
          }
        };
      },
      async removeEntry(name){
        await directory.removeEntry(name);
        live-=sizes.get(name);sizes.delete(name);
      }
    };
    const begin=performance.now(),meta={id:"fixture",lineage:"list",title:"Synthetic staging"};
    const writer=await ReaderArchive.writer(measured,meta),assets=new Map();
    const chunk=new Uint8Array(262144),view=new DataView(chunk.buffer),encoder=new TextEncoder();
    for(let i=0;i<15000;i++){
      const path=`assets/file-${i}.bin`,asset=writer.stage(),stream=await asset.createWritable();
      if(i===0){
        for(let block=0;block<16384;block++){view.setUint32(0,block,true);await stream.write(chunk);}
        await stream.write(new Uint8Array(37).fill(91));
      }else await stream.write(encoder.encode(`asset-${i}`));
      await stream.close();assets.set(path,asset);
      for(const role of ["user","assistant"]){
        const id=`${role}-${i}`;
        await writer.begin({id,role,assets:role==="user"?[path]:[]});
        await writer.text(`message-${id}`+(role==="user"?` [asset](${path})`:""));await writer.end();
      }
    }
    const staged=performance.now(),scratch=live;
    const file=await writer.finish(assets);
    const finished=performance.now(),names=[];
    for await(const key of directory.keys())names.push(key);
    if(names.length!==1||names[0]!=="import.zip"||file.size!==output||live!==output||
       largest>8*1024*1024||peak>Math.max(output,scratch)+9*1024*1024)throw Error("Unexpected staging footprint");
    const url=URL.createObjectURL(file);
    let filename;
    try{
      const id=await chrome.downloads.download({url,filename:"synthetic.zip",saveAs:false});
      for(;;){
        const [item]=await chrome.downloads.search({id});
        if(item?.state==="complete"){filename=item.filename;break;}
        if(!item||item.state!=="in_progress")throw Error("Independent download failed");
        await new Promise(ok=>setTimeout(ok,250));
      }
    }finally{URL.revokeObjectURL(url);}
    return {filename,zip:file.size,sha256:meta.zipDigest,scratch,peak,largest,stageMs:staged-begin,packageMs:finished-staged};
  },attempt);
  report.browserMs=performance.now()-started;
  const {filename}=report.package;
  delete report.package.filename;
  const download=fs.realpathSync(filename);
  assert(download.startsWith(fs.realpathSync(out)+path.sep));
  assert.equal(fs.statSync(download).size,report.package.zip);
  console.log(JSON.stringify(report.package));
  const result=cp.execFileSync("python3",["-B",path.join(__dirname,"../tests/reader_staging_verify.py"),
    download,report.package.sha256],{encoding:"utf8"});
  report.verified=JSON.parse(result);
  // Only the verified download is needed for the isolated API round trip.
  await page.evaluate(async key=>{
    const root=await navigator.storage.getDirectory();
    await root.removeEntry(key,{recursive:true});
  },attempt);
  if(process.env.GITHUB_OUTPUT){
    assert(!/[\r\n]/.test(download));
    fs.appendFileSync(process.env.GITHUB_OUTPUT,`archive=${download}\ndigest=${report.package.sha256}\n`);
  }
})().catch(e=>{report.failure=e.message;console.error(e);process.exitCode=1;}).finally(async()=>{
  if(browser)await browser.close();
  fs.writeFileSync(path.join(out,"result.json"),JSON.stringify(report,null,2));
  console.log(JSON.stringify(report));
});
