const test=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),vm=require("node:vm"),path=require("node:path");
const event={addListener(){}},id="a".repeat(32);
function fixture(){
  const listeners=[],downloads=[];let active=true,confirmed=true;
  const env=vm.createContext({URL,Date,importScripts(){},chrome:{runtime:{id,getURL:p=>`chrome-extension://${id}/${p}`,onMessage:{addListener:f=>listeners.push(f)},onInstalled:event,onStartup:event},
    storage:{onChanged:event},alarms:{onAlarm:event},downloads:{onChanged:event,async download(options){downloads.push(options);return 9;}},
    tabs:{async get(){return {active,url:"https://chatgpt.com/c/synthetic",discarded:false};},async sendMessage(_id,_message,options){assert.equal(options.documentId,"document");return {current:confirmed};}}}});
  env.ReaderStore=env.chrome.storage;
  for(const file of ["attachment-actions.js","background.js"])vm.runInContext(fs.readFileSync(path.join(__dirname,"../reader",file),"utf8"),env);
  const sender={id,tab:{id:1},documentId:"document",frameId:0,url:"https://chatgpt.com/c/synthetic",origin:"https://chatgpt.com",documentLifecycle:"active"};
  return {downloads,setActive:value=>{active=value;},setConfirmed:value=>{confirmed=value;},send:(patch={},who={})=>new Promise(resolve=>{
    const handled=listeners[0]({kind:"source-attachment-download",path:"/c/synthetic",url:"https://files.oaiusercontent.com/file",filename:"../report.pdf",...patch},{...sender,...who},resolve);
    if(handled===false)resolve({ignored:true});
  })};
}
test("background download accepts only a confirmed foreground top-level source and a safe handoff",async()=>{
  const f=fixture();assert.equal((await f.send()).downloadId,9);assert.equal(f.downloads.length,1);
  assert.equal(f.downloads[0].filename,"report.pdf");assert.equal(f.downloads[0].saveAs,true);
  for(const who of [{id:"other"},{frameId:1},{documentId:null},{documentLifecycle:"prerender"},{origin:"https://evil.test"}])assert.ok((await f.send({},who)).ignored);
  f.setActive(false);assert.equal((await f.send()).error,"changed");f.setActive(true);
  f.setConfirmed(false);assert.equal((await f.send()).error,"changed");f.setConfirmed(true);
  assert.equal((await f.send({path:"/c/different"})).error,"changed");
  assert.equal((await f.send({url:"https://evil.test/file"})).error,"unavailable");
  assert.equal(f.downloads.length,1,"rejected paths must never reach Chrome downloads");
});
