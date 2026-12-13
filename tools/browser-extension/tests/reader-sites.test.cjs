// Exercise the packaged client, including a cold restart with the same storage.
const test=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),os=require("node:os"),vm=require("node:vm");
const {spawnSync}=require("node:child_process"),{unzipSync}=require("../reader/vendor/fflate-0.8.3.js");
const a="https://reader.example.test",b="https://alias.example.test";
const dir=fs.mkdtempSync(path.join(os.tmpdir(),"reader-sites-"));
function build(alias,out){
  return spawnSync(process.execPath,[path.join(__dirname,"../scripts/package-reader.cjs"),a,path.join(dir,out),"--alias",alias,"--zip"],{encoding:"utf8"});
}
const result=build(b,"installed");
assert.equal(result.status,0,result.stderr);
const archive=unzipSync(fs.readFileSync(path.join(dir,fs.readdirSync(dir).find(f=>f.endsWith("-sites.zip")))));
const read=name=>Buffer.from(archive[name]).toString();

test("private site build grants only the two exact Reader origins and rejects invalid aliases before packaging",()=>{
  const manifest=JSON.parse(read("manifest.json"));
  assert.deepEqual(manifest.host_permissions,[a+"/*",b+"/*","https://chatgpt.com/*","https://images.openai.com/*"]);
  assert.equal(manifest.content_security_policy.extension_pages.split("connect-src ")[1],"'self' "+a+" "+b+" https://images.openai.com");
  for(const alias of [a,"http://alias.example.test","https://chatgpt.com","https://*.test",b+"/path",b+"?token","https://user@alias.example.test"]){
    assert.notEqual(build(alias,"invalid").status,0);
    assert.equal(fs.existsSync(path.join(dir,"invalid")),false);
  }
});
function storage(data){
  return {
    async setAccessLevel(){},
    async get(keys){
      return keys==null?structuredClone(data):Object.fromEntries([].concat(keys).map(k=>[k,structuredClone(data[k])]));
    },
    async set(values){Object.assign(data,structuredClone(values));},
    async remove(keys){for(const k of [].concat(keys))delete data[k];},
    async clear(){for(const k of Object.keys(data))delete data[k];},
  };
}
function profile(){
  const local={readerInstanceOrigin:a,device:{id:"old",user:"owner",origin:a},jobs:[{phase:"done"}],batchMappings:[{}],seenWarnings:["seen"],hiddenTasks:["folded"]};
  const session={access:{origin:a,device:"old",until:Date.now()+60000,token:"synthetic-first"}};
  const calls=[],reloads=[];
  async function start(){
    const env=vm.createContext({
      chrome:{storage:{local:storage(local),session:storage(session)},runtime:{reload:()=>reloads.push(true)}},
      TextEncoder,URL,navigator:{locks:{request:async(name,fn)=>fn()}},
      fetch:async(url,opts)=>{calls.push([url,opts.headers.Authorization]);return {ok:true};},
    });
    for(const file of ["config.js","progress.js","batch-model.js","client.js"])vm.runInContext(read(file),env);
    await env.ReaderClient.trust;
    return env;
  }
  return {start,local,session,calls,reloads};
}
test("site change pins credentials to their original site across reload and worker restart",async()=>{
  const p=profile(),first=await p.start();
  await first.ReaderClient.request("old","capabilities");
  assert.equal(await first.ReaderClient.changeSite("READER.EXAMPLE.TEST/","old"),false);
  for(const bad of ["elsewhere.test",b+"/login",b+"?x",b+"#x","http://alias.example.test","https://user@alias.example.test"])
    await assert.rejects(first.ReaderClient.changeSite(bad,"old"),/site-invalid/);
  await assert.rejects(first.ReaderClient.changeSite(b,"different"),/owner-changed/);
  assert.equal(p.reloads.length,0);
  assert.equal(await first.ReaderClient.changeSite(" ALIAS.EXAMPLE.TEST ","old"),true);
  assert.deepEqual(p.local,{readerInstanceOrigin:b});
  assert.deepEqual(p.session,{});
  assert.equal(p.reloads.length,1);
  assert.equal(first.READER_ORIGIN,a);
  await assert.rejects(first.ReaderClient.request("old","capabilities"),/instance changed/);
  const second=await p.start();
  assert.equal(second.READER_ORIGIN,b);
  assert.equal(await second.ReaderClient.boundDevice(),undefined);
  p.local.device={origin:b,user:"owner",id:"new"};
  p.session.access={origin:b,device:"new",until:Date.now()+60000,token:"synthetic-second"};
  const worker=await p.start();
  await worker.ReaderClient.request("new","capabilities");
  assert.deepEqual(p.calls,[[a+"/api/extension/v1/capabilities","Bearer synthetic-first"],[b+"/api/extension/v1/capabilities","Bearer synthetic-second"]]);
  assert.equal(await worker.ReaderClient.changeSite(a,"new"),true);
  assert.equal((await p.start()).READER_ORIGIN,a);
});
test("site change leaves pending captures, exports, plans, receipts and pairing untouched",async()=>{
  for(const [local,session] of [
    [{jobs:[{phase:"source-starting"}]},{}],[{jobs:[{phase:"append-ready"}]},{}],
    [{batchBacklog:[{items:[{conflictKey:"unresolved"}]}]},{}],[{exportJob:{id:"in-progress"}},{}],
    [{},{pairing:{until:Date.now()+60000}}],[{},{"ticket:pending":{expires:Date.now()+60000}}],
  ]){
    const p=profile(),env=await p.start();
    Object.assign(p.local,local);Object.assign(p.session,session);
    const before=structuredClone([p.local,p.session]);
    await assert.rejects(env.ReaderClient.changeSite(b,"old"),/site-busy/);
    assert.deepEqual([p.local,p.session],before);
    assert.equal(p.reloads.length,0);
  }
});
test("unlisted saved origin is not a source of permissions",async()=>{
  const p=profile();
  p.local.readerInstanceOrigin=p.local.device.origin="https://other.test";
  const env=await p.start();
  assert.equal(env.READER_ORIGIN,a);
  assert.equal(await env.ReaderClient.boundDevice(),undefined);
  assert.deepEqual(p.session,{});
  assert.equal(p.calls.length,0);
});
