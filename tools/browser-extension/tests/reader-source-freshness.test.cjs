const test=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs'),path=require('node:path');
const crypto=require('node:crypto').webcrypto;
const scope='a'.repeat(64),digest='b'.repeat(64),device='00000000-0000-4000-8000-000000000001',cid='00000000-0000-4000-8000-000000000002';
const read=name=>fs.readFileSync(path.join(__dirname,'../reader',name),'utf8');
function context(){const c=vm.createContext({crypto,TextEncoder,TextDecoder,performance,setTimeout,console});
  vm.runInContext(read('progress.js'),c);vm.runInContext(read('source-file.js'),c);return c;}
function raw(messages){return {source:'conversation-tree',ids:new Set(messages.map(m=>m.id)),
  sourceEdge:id=>[id,id==='0'?null:String(+id-1)],messageOrder:()=>new Map(messages.map((m,i)=>[m.id,i])),
  rawMessage:async id=>messages.find(m=>m.id===id),rows(){assert.fail('No body/card conversion in a freshness check');}};}
test('raw freshness is ordered, branch-scoped and independent of rendered images and request labels',async()=>{
  const c=context(),m=[{id:'0',content:{parts:['Question']},metadata:{request_id:'one'},update_time:1},
    {id:'1',content:{parts:['Answer']},metadata:{request_id:'two'},update_time:2}];
  const a=await c.ReaderSourceFile.fingerprint(raw(m),scope);
  const same=structuredClone(m);same[0].update_time=99;same[1].metadata.request_id='new';
  assert.equal((await c.ReaderSourceFile.fingerprint(raw(same),scope)).digest,a.digest);
  const extra=[...same,{id:'2',content:{parts:['Next']}}],b=await c.ReaderSourceFile.fingerprint(raw(extra),scope,2);
  assert.equal(b.prefix,a.digest);assert.equal(b.count,3);
  extra[0].content.parts[0]='Edited';assert.notEqual((await c.ReaderSourceFile.fingerprint(raw(extra),scope,2)).prefix,a.digest);
  assert.notEqual((await c.ReaderSourceFile.fingerprint(raw(m),'c'.repeat(64))).digest,a.digest);
  const changed=raw(m);changed.sourceEdge=id=>[id,'different-branch'];
  assert.notEqual((await c.ReaderSourceFile.fingerprint(changed,scope)).digest,a.digest);
  await assert.rejects(c.ReaderSourceFile.fingerprint(raw(m),scope,0,()=>{throw Error('cancel');}),/cancel/);
});
test('a normal source click creates durable scoped consent; an observation, selection or automatic retry cannot mint consent',()=>{
  const c=context(),t={mode:'save',device,user:'owner',attempt:cid,sourceKey:digest,project:null,existing:null,textOnly:false},m={lineage:'tree',scope,branch:digest};
  const a=c.ReaderProgress.captureApproval(t,m);assert.equal(a.key,cid);assert.equal(a.scope,scope);
  const j={mode:'save',device,key:cid,sourceKey:digest,approval:a};
  assert(c.ReaderProgress.reviewPolicy(j,{action:'new',source_key:digest,project_id:null,partial:false,live_share:false}).clean);
  for(const patch of [{mode:'append'},{batch:'other'},{replacementOf:'old'}])assert.equal(c.ReaderProgress.captureApproval({...t,...patch},m),null);
  const uploadOnly=c.ReaderProgress.captureApproval({...t,doc:'verified-browser-document'},{lineage:'tree'});
  assert.equal(uploadOnly.scope,'capture-document:verified-browser-document');
  assert.equal(c.ReaderProgress.sourceSnapshotValid(uploadOnly),false);
  assert.equal(c.ReaderProgress.canRecapture({...j,approval:uploadOnly}),false);
  assert.equal(c.ReaderProgress.captureApproval(t,{lineage:'tree'}),null,'neither workspace nor document is not permission');
});
async function statusFixture(details=true,preserveLocal=false){
  const c=context(),key=await c.ReaderProgress.sourceKey('synthetic');let body={conversation_id:cid,intact:true,source_digest:digest};
  const saved={version:1,scope,count:3,digest:'c'.repeat(64)};
  const j={device,sourceKey:key,key:cid,iid:cid,phase:'done',mode:'save',sourceSnapshot:saved,result:{completeness:'partial'},partial:true};
  const local={device:{id:device,origin:'https://reader.example.test'},jobs:[j]},calls=[];
  const excerptId='00000000-0000-4000-8000-000000000003';let excerptStatus='committed';
  Object.assign(c,{READER_ORIGIN:local.device.origin,source:()=>true,currentSource:async()=>true,
    ReaderClient:{trust:Promise.resolve(),rememberedSource:async()=>false,json:(_method,data)=>data,request:async(_device,p,opts)=>{
      calls.push(p);
      if(p==='imports/'+excerptId)return {json:async()=>({mode:'selective_append',status:excerptStatus,result:{added:1,skipped:0,partial:false}})};
      if(p.startsWith('imports/'))assert.equal(p,'imports/'+cid+(details?'?source_details=true':''));
      return {json:async()=>p==='capabilities'?{source_details:details,preserve_local_append:preserveLocal}:p==='sources/status'?body:
        {status:'committed',conversation_id:cid,...(details?{source_digest:digest}:{}),result:j.result}};}},
    chrome:{storage:{local:{get:async()=>local}},runtime:{onConnect:{addListener(){}}},tabs:{onActivated:{addListener(){}}}}});
  c.ReaderStore=c.chrome.storage;
  vm.runInContext(read('source-actions.js'),c);
  const state=extra=>c.ReaderSourceAction({kind:'source-state',...extra},{tab:{id:1},documentId:'doc'},'/c/synthetic',async()=>{});
  return {state,j,saved,calls,local,excerptId,excerptStatus:v=>{excerptStatus=v;},set:value=>{body=value;}};
}
test('freshness wins over an old partial badge; only verified complete latest opens Reader',async()=>{
  const f=await statusFixture();assert.equal((await f.state()).probe.count,3);
  assert.equal((await f.state({snapshot:{...f.saved,count:4,digest:'e'.repeat(64),prefix:f.saved.digest}})).state,'update');
  assert.equal((await f.state({snapshot:f.saved})).state,'partial');
  f.j.scopeComplete=true;f.j.intent={textOnly:true};assert.equal((await f.state({snapshot:f.saved})).state,'current');
  f.j.scopeComplete=false;assert.equal((await f.state({snapshot:f.saved})).state,'partial');
  f.j.partial=false;f.j.result.completeness='complete';assert.equal((await f.state({snapshot:f.saved})).state,'current');
  assert.equal((await f.state({snapshot:{...f.saved,digest:'f'.repeat(64)}})).state,'changed-source');
  f.set({conversation_id:cid,intact:false,source_digest:digest});assert.equal((await f.state({snapshot:f.saved})).state,'changed-source');
  f.set({conversation_id:null,targets:[],intact:false,source_digest:null});assert.equal((await f.state({snapshot:f.saved})).state,'save');
  f.set({conversation_id:null,targets:[{id:cid}],intact:false});assert.equal((await f.state({snapshot:f.saved})).state,'previous');
  assert(!f.calls.some(p=>/commit|target|transfers/.test(p)),'status is read-only');
});
test('local Reader edits do not invalidate a verified source cursor on a capable server',async()=>{
  const f=await statusFixture(true,true);
  f.set({conversation_id:cid,intact:false,can_update:true,source_digest:digest});
  assert.equal((await f.state({snapshot:{...f.saved,count:4,digest:'e'.repeat(64),prefix:f.saved.digest}})).state,'update');
  f.j.partial=false;f.j.result.completeness='complete';
  assert.equal((await f.state({snapshot:f.saved})).state,'current');
  assert.equal((await f.state({snapshot:{...f.saved,digest:'f'.repeat(64)}})).state,'changed-source');
  f.set({conversation_id:cid,intact:false,can_update:false,source_digest:digest});
  assert.equal((await f.state({snapshot:f.saved})).state,'changed-source');
});
test('a legacy Reader receipt never requests source details or certifies freshness',async()=>{
  const f=await statusFixture(false);
  f.j.partial=false;f.j.result.completeness='complete';
  const state=await f.state({snapshot:f.saved,attempt:cid});
  assert.notEqual(state.state,'current');assert.equal(state.probe,undefined);
  assert.deepEqual(f.calls,['capabilities','imports/'+cid]);
});
test('completed or cancelled excerpts return to the whole-source control, including late receipts',async()=>{
  const f=await statusFixture(true,true);f.j.partial=false;f.j.result.completeness='complete';
  const excerpt={device,sourceKey:f.j.sourceKey,key:f.excerptId,iid:f.excerptId,mode:'append',phase:'append-complete'};
  f.local.jobs.push(excerpt);
  for(const phase of ['append-complete','cancelled']){
    excerpt.phase=phase;
    assert.equal((await f.state({snapshot:f.saved})).state,'current');
  }
  for(const status of ['committed','cancelled']){
    excerpt.phase='append-ready';f.excerptStatus(status);
    assert.equal((await f.state({snapshot:f.saved})).state,'current');
  }
  f.excerptStatus('previewed');assert.equal((await f.state()).state,'append-ready');
  f.excerptStatus('failed');assert.equal((await f.state()).state,'append-review');
  f.local.jobs.shift();f.excerptStatus('committed');
  assert.equal((await f.state()).state,'destination','an excerpt alone does not establish a full-save destination');
  assert(!f.calls.some(p=>/commit|target|transfers/.test(p)));
});
