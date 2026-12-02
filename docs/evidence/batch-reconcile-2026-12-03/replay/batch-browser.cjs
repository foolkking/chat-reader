'use strict';
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto'),assert=require('node:assert/strict');
const pw=require(process.env.REPLAY_PLAYWRIGHT);
const root=fs.realpathSync(process.env.REPLAY_TEMP),d=fs.realpathSync(process.env.BATCH_LAB),base='http://127.0.0.1:18792',id='gihbiofiiflkckcmomddkkjkoifkddfi';
assert.equal(path.dirname(d),root);assert.equal(process.env.PUBLIC_WEB_BASE_URL,base);
const extension=path.join(d,'fixture-extension'),profile=path.join(d,'browser-profile'),url='chrome-extension://'+id;
const sleep=ms=>new Promise(r=>setTimeout(r,ms)),phases=[];
function step(text){phases.push({text,at:new Date().toISOString()});console.log(text);}
function chat(n){
 const source='batch-fixture-'+n,file=n?{metadata:{attachments:[{id:'file-missing-'+n,name:'fixture.pdf'}]}}:{};
 return {id:source,project_id:null,title:'Fixture '+n,current_node:'a',mapping:{
   u:{parent:null,children:['a'],message:{id:'u-'+n,author:{role:'user'},content:{content_type:'text',parts:['Synthetic request '+n]},...file}},
   a:{parent:'u',children:[],message:{id:'a-'+n,author:{role:'assistant'},content:{content_type:'text',parts:['Synthetic answer '+n]}}}
 }};
}
const data=Array.from({length:5},(_,i)=>chat(i));
let ctx,page,admin;
async function launch(version){
 fs.cpSync(fs.realpathSync(process.env[version==='old'?'REPLAY_OLD':'REPLAY_NEW']),extension,{recursive:true});
 ctx=await pw.chromium.launchPersistentContext(profile,{executablePath:process.env.REPLAY_EDGE,headless:true,ignoreDefaultArgs:['--disable-extensions'],
  args:['--disable-extensions-except='+extension,'--load-extension='+extension],viewport:{width:950,height:770},locale:'zh-CN'});
 const worker=ctx.serviceWorkers()[0]||await ctx.waitForEvent('serviceworker',{timeout:12000});
 assert.equal(worker.url(),url+'/background.js');page=await ctx.newPage();await page.goto(url+'/center.html');
 assert.equal(await page.evaluate(()=>chrome.runtime.getManifest().version),version==='old'?'0.3.9':'0.3.10');
}
async function pair(){
 admin=await pw.request.newContext({baseURL:base,extraHTTPHeaders:{Origin:base}});
 const login=await admin.post('/api/auth/login',{data:{email:process.env.ADMIN_EMAIL,password:process.env.ADMIN_PASSWORD}});assert.equal(login.status(),200);
 const user=(await(await admin.get('/api/auth/session')).json()).user_id,verifier=crypto.randomBytes(32).toString('base64url');
 const auth=await admin.post('/api/extension-devices/authorize',{data:{client:id,state:crypto.randomBytes(32).toString('base64url'),challenge:crypto.createHash('sha256').update(verifier).digest('base64url'),expected_user_id:user}});
 assert.equal(auth.status(),200);
 const code=new URL((await auth.json()).redirect).searchParams.get('code');
 const exchange=await fetch(base+'/api/extension/v1/token',{method:'POST',headers:{Origin:url,'Content-Type':'application/json'},body:JSON.stringify({client:id,verifier,code})});assert.equal(exchange.status,200);
 const grant=await exchange.json();
 await page.evaluate(async({grant,base})=>{await ReaderClient.trust;await chrome.storage.local.set({device:{origin:base,id:grant.device_id,user:grant.user_id,name:grant.account,refresh:grant.refresh_token}});
   await chrome.storage.session.set({access:{origin:base,device:grant.device_id,token:grant.access_token,until:Date.now()+grant.expires_in*1000-15000}});},{grant,base});
 await page.reload();
}
async function select(items=data,pg=page){
 await pg.locator('#source-file').setInputFiles({name:'conversations.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify(items))});
 await pg.waitForFunction(n=>document.querySelectorAll('#source-rows input').length===n,items.length);
 for(const box of await pg.locator('#source-rows input').all())await box.check();
 await pg.waitForFunction(()=>!document.querySelector('#target-mode').disabled);
 const controls=await pg.locator('#target-mappings select').all();for(const c of controls)if(await c.inputValue()==='unset')await c.selectOption('');
 await pg.waitForFunction(()=>!document.querySelector('#confirm-import').disabled);
}
const jobs=pg=>pg.evaluate(async()=>{const {batchPlan:p,jobs=[]}=await chrome.storage.local.get(['batchPlan','jobs']);return p?.items.map(i=>{
 const j=jobs.find(x=>x.key===(i.keptKey||i.key));return {source:i.id,key:i.keptKey||i.key,phase:j?.phase,iid:j?.iid,cid:j?.cid,action:j?.result?.action,
  partial:j?.result?.completeness,review:j?.review?.action,reason:j?.review?.reason,skip:i.skipped,approval:!!j?.approval};})||[];});
async function waitJobs(predicate,label,limit=110000){
 const start=Date.now();let v=[];
 while(Date.now()-start<limit){v=await jobs(page);if(predicate(v))return v;await sleep(450);}
 console.log('unmet',label,v.map(x=>[x.source,x.phase,x.action,x.review,x.reason,x.approval]),await page.locator('#error').textContent());throw Error(label);
}
const writes=()=>fs.existsSync(path.join(d,'writes.tsv'))?fs.readFileSync(path.join(d,'writes.tsv'),'utf8').trim().split('\n').filter(Boolean):[];
const count=(list,suffix)=>list.filter(l=>l.includes('/'+suffix+'\t')).length;
async function src(source){return page.evaluate(async source=>{const {device}=await chrome.storage.local.get('device');return (await ReaderClient.request(device.id,'sources/status',ReaderClient.json('POST',{source_id:source,binding_details:true}))).json();},source);}
async function main(){
 await launch('old');await pair();await select();await page.locator('#confirm-import').click();
 await waitJobs(js=>js.length===5&&js.every(x=>['done','review'].includes(x.phase)),'initial five analyzed');
 await page.locator('#tasks-toggle').click();for(let n=1;n<=4;n++){
   const row=page.locator('#task-rows li').filter({hasText:'Fixture '+n});await row.locator('[data-action=review]').click();
 }
 const seed=await waitJobs(js=>js.length===5&&js.every(x=>x.phase==='done'),'five seed writes');
 step('Old extension imported five synthetic originals through the running Reader and worker');
 for(const s of seed){const response=await admin.delete('/api/conversations/'+s.cid);assert([200,202,204].includes(response.status()),'owner deletion '+response.status());}
 for(const s of seed){const r=await src(s.source);assert(!r.conversation_id&&r.rebind);}
 await page.reload();await select();await page.locator('#confirm-import').click();
 const old=await waitJobs(js=>js.length===5&&js.every(x=>x.phase==='review'&&x.reason==='cleared_target'),'five retained previews');
 const before=writes();assert.equal(count(before,'finish'),10);await page.screenshot({path:path.join(d,'before.png')});
 step('0.3.9 left five distinct received requests at review after actual owner deletion');
 await ctx.close();ctx=null;await launch('new');await select();
 const tab2=await ctx.newPage();await tab2.goto(url+'/center.html');await select(data,tab2);
 assert.equal(writes().length,before.length);fs.writeFileSync(path.join(d,'fail-one-read'),'1');
 await Promise.all([page.locator('#confirm-import').click(),tab2.locator('#confirm-import').click()]);
 const mixed=await waitJobs(js=>js.length===5&&js[0].phase==='done'&&js.slice(1).every(x=>x.phase==='review'),'one auto save and four inline choices');
 assert.equal(mixed[0].action,'created');assert(mixed.every((j,i)=>j.iid===old[i].iid&&j.key===old[i].key));assert(await page.locator('#tasks-step').isHidden());
 assert.equal(await page.locator('#source-rows [data-action=review]').count(),4);
 assert(fs.existsSync(path.join(d,'503-observed')));assert.equal(count(writes().slice(before.length),'commit'),1);
 await page.screenshot({path:path.join(d,'after.png')});await tab2.close();
 step('Two extension tabs reused all five uploads after restart and GET 503; one automatically committed');
 const visibleBefore=await page.locator('#source-rows input:checked').count();assert.equal(visibleBefore,5);
 for(let n=1;n<=3;n++){
   const row=page.locator(`#source-rows li[data-id="batch-fixture-${n}"]`);await row.locator('[data-action=review]').focus();await page.keyboard.press('Enter');
 }
 await page.locator('#source-rows li[data-id="batch-fixture-4"] [data-action=skip]').click();
 const settled=await waitJobs(js=>js.slice(0,4).every(j=>j.phase==='done')&&js[4].skip,'three manual partial writes, one skip');
 assert.equal(count(writes().slice(before.length),'finish'),0);assert.equal(count(writes().slice(before.length),'commit'),4);
 await page.locator('#tasks-toggle').click();
 await sleep(650);console.log('Actual Tasks summary:',await page.locator('#task-summary').textContent());
 await page.waitForFunction(()=>/4\s*\/\s*5/.test(document.querySelector('#task-summary').textContent)&&/跳过 1|Skipped 1/i.test(document.querySelector('#task-summary').textContent));
 await page.locator('#tasks-toggle').click();
 for(const [i,j] of settled.entries()){const r=await src(j.source);if(i<4){assert.equal(r.conversation_id,j.cid);assert.notEqual(seed[i].cid,j.cid);}else assert.equal(r.conversation_id,null);}
 const extended=chat(0);extended.current_node='u2';extended.mapping.a.children=['u2'];extended.mapping.u2={parent:'a',children:[],message:{id:'next-u',author:{role:'user'},content:{content_type:'text',parts:['Next synthetic message']}}};
 await page.reload();await select([extended]);await page.locator('#confirm-import').click();const tail=await waitJobs(js=>js.length===1&&js[0].phase==='done','next verified increment');assert.equal(tail[0].cid,settled[0].cid);assert.equal(tail[0].action,'appended');
 step('Three partial saves and one skip resolved inline; the next import appended to the recreated original');
 const share=await admin.post('/api/conversations/'+tail[0].cid+'/shares',{data:{scope:'conversation',content_mode:'live'}});assert.equal(share.status(),200);
 const branch=chat(1);branch.mapping.a.message.content.parts=['A different synthetic branch'];
 const changed=structuredClone(extended);changed.current_node='a2';changed.mapping.u2.children=['a2'];changed.mapping.a2={parent:'u2',children:[],message:{id:'a-last',author:{role:'assistant'},content:{content_type:'text',parts:['Shared new answer']}}};
 const fresh=chat(9);delete fresh.mapping.u.message.metadata;
 await page.reload();await select([branch,changed,fresh]);const preExtra=writes();await page.locator('#confirm-import').click();
 await waitJobs(js=>js.length===3&&js[0].reason==='source_changed'&&js[1].review==='append'&&js[2].phase==='done','two consequential decisions do not block new sibling');
 const reasons=await page.locator('#source-rows').textContent();
 assert.match(reasons,/missing file|缺 1 个附件/i);assert.match(reasons,/live share|实时分享/i);assert.match(reasons,/source branch|来源分支/i);
 assert.equal(count(writes().slice(preExtra.length),'commit'),1);
 const changedRow=page.locator('#source-rows li[data-id="batch-fixture-1"]'),sharedRow=page.locator('#source-rows li[data-id="batch-fixture-0"]');
 await changedRow.locator('[data-action=review]').click();await sharedRow.locator('[data-action=skip]').click();
 const final=await waitJobs(js=>js.length===3&&js[0].phase==='done'&&js[1].skip&&js[2].phase==='done','compound resolution and skip');
 assert.equal(final[0].action,'separate_copy');assert.equal((await src('batch-fixture-1')).conversation_id,settled[1].cid);assert.equal(count(writes().slice(preExtra.length),'commit'),2);
 await page.reload();await select([fresh]);await page.locator('#confirm-import').click();
 const identical=await waitJobs(js=>js.length===1&&js[0].phase==='done','same data');assert.equal(identical[0].action,'unchanged');assert.equal(identical[0].cid,final[2].cid);
 step('A real branch conflict and missing file took one decision, live sharing could be skipped, and the unaffected sibling was saved then verified unchanged');
 fs.writeFileSync(path.join(d,'result.json'),JSON.stringify({phases,old:old.map(j=>j.reason),automatic:1,partialSaves:3,skipped:1,reusedRequests:5,reuploads:0,commits:4,injected503:1,twoTabs:true,nextUpdate:tail[0].action,extra:{compound:final[0].action,liveShareSkipped:true,sibling:final[2].action,identical:identical[0].action}},null,2));
}
main().catch(e=>{console.error((e.message||'fixture error').split('\n').slice(0,6).join('\n'));process.exitCode=1;}).finally(async()=>{await ctx?.close();await admin?.dispose();});
