const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
// Real ReaderClient and its shared device lock; no real grant or external network.
async function fixture(pairOwner){
  const origin='https://reader.example.test',local={device:{id:'dev',user:'user',origin,refresh:'initial'}},session={access:{origin,device:'dev',until:Date.now()+60000,token:'stale'}},calls=[];
  const store=o=>({setAccessLevel:async()=>{},get:async keys=>Object.fromEntries([].concat(keys).map(k=>[k,o[k]])),set:async v=>Object.assign(o,v),remove:async keys=>{for(const k of [].concat(keys))delete o[k];},clear:async()=>{for(const k of Object.keys(o))delete o[k];}});
  let tail=Promise.resolve();const locks={request:(_name,f)=>{const next=tail.then(f,f);tail=next.catch(()=>{});return next;}};
  const context=vm.createContext({READER_ORIGIN:origin,TextEncoder,URL,crypto:require('node:crypto').webcrypto,navigator:{locks,userAgent:"Chrome/123"},chrome:{storage:{local:store(local),session:store(session)},runtime:{id:'synthetic'}},fetch:async(url,opts)=>{const command=new URL(url).pathname.split('/').pop(),auth=opts.headers?.Authorization;calls.push({command,method:opts.method||'GET'});if(command==='start')return Response.json({code:'DEMO',device_code:'mock',expires_in:600});if(command==='poll')return Response.json({device_id:'new-device',user_id:pairOwner,refresh_token:'synthetic-refresh',access_token:'synthetic-access',expires_in:120});if(command==='token')return Response.json({user_id:'user',device_id:'dev',refresh_token:'new-refresh',access_token:'new-access',expires_in:600});return new Response(null,{status:auth==='Bearer new-access'?204:401});}});
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../reader/client.js'),'utf8'),context);await context.ReaderClient.trust;return {client:context.ReaderClient,calls,local,session};
}
test('two stale reads share one token rotation, preserve device, and both recover',async()=>{const f=await fixture();const replies=await Promise.all([f.client.request('dev','projects'),f.client.request('dev','capabilities')]);assert.deepEqual(replies.map(r=>r.status),[204,204]);assert.equal(f.calls.filter(x=>x.command==='token').length,1);assert.equal(f.local.device.refresh,'new-refresh');});
test('after renewing access an uncertain write is not sent twice; next independent request works',async()=>{const f=await fixture();await assert.rejects(f.client.request('dev','imports',{method:'POST'}),e=>e.code==='ACCESS_RENEWED');assert.equal(f.calls.filter(x=>x.command==='imports').length,1);assert.equal((await f.client.request('dev','projects')).status,204);});
test('refreshing against an older Reader clears a prior email instead of inventing one from a display name',async()=>{
 const f=await fixture();f.local.device.email='prior@example.test';f.local.device.name='display@example.test';
 await f.client.request('dev','projects');
 assert.equal(f.local.device.email,null);assert.equal(f.local.device.id,'dev');
});

test('reconnecting does not revoke an old grant or transfer pending requests across users',async()=>{
 for(const who of ['user','different']){const f=await fixture(who);f.local.jobs=[{device:'dev',key:'pending'}];f.local.batchMappings=[{user:'user',source:'scope'}];
  assert.equal((await f.client.pair('reconnect')).code,'DEMO');assert.equal((await f.client.pair('status')).code,'DEMO');assert.equal(f.local.device.id,'dev');assert.equal(f.local.jobs.length,1);
  f.session.pairing.after=0;assert.equal((await f.client.pair('poll')).connected,true);assert.equal(f.local.device.id,'new-device');
  assert.equal(f.local.batchMappings?.length,who==='user'?1:undefined);assert.equal(f.local.jobs?.[0]?.device,who==='user'?'dev':undefined);assert(!f.calls.some(c=>c.command==='imports'||c.method==='DELETE'));
 }});
