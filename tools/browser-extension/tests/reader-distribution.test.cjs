const test=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),os=require("node:os"),path=require("node:path"),{spawnSync}=require("node:child_process");
const {unzipSync,zipSync}=require("../reader/vendor/fflate-0.8.3.js");
const root=path.resolve(__dirname,".."),reference="https://reader.example.test",lab="http://127.0.0.1:18383";
const sha=b=>require("node:crypto").createHash("sha256").update(b).digest("hex");
function build(src,into,origin){
  fs.mkdirSync(into);
  const r=spawnSync(process.execPath,[path.join(src,"scripts/package-reader.cjs"),origin,path.join(into,"extension"),"--zip"],{encoding:"utf8"});
  assert.equal(r.status,0,r.stderr);
  const leaf=fs.readdirSync(into).find(n=>n.endsWith(".zip"));
  return {bytes:fs.readFileSync(path.join(into,leaf)),sum:fs.readFileSync(path.join(into,leaf+".sha256"),"utf8"),output:r.stdout};
}
test("the CI reference and private installer are independent of Git checkout line endings",()=>{
  const t=fs.mkdtempSync(path.join(os.tmpdir(),"reader-lines-")),original=build(root,path.join(t,"original"),reference);
  const members=Object.keys(unzipSync(original.bytes)).filter(n=>!["config.js","manifest.json"].includes(n));
  const inputs=["scripts/package-reader.cjs","reader/public-key.txt",...members.map(n=>n==="LICENSE"?n:
    (/^(?:licenses\/|locales\/|THIRD_PARTY_NOTICES\.md$|fast-text\.js$|source-dom\.js$|dil-render\.js$|i18n\.js$)/.test(n)?"extension/":"reader/")+n)];
  const results=["lf","crlf"].map(mode=>{
    const src=path.join(t,mode);
    for(const rel of inputs){const dest=path.join(src,rel),raw=fs.readFileSync(path.join(root,rel));
      fs.mkdirSync(path.dirname(dest),{recursive:true});
      fs.writeFileSync(dest,rel.endsWith(".png")?raw:Buffer.from(raw.toString("latin1").replace(/\r?\n/g,mode==="lf"?"\n":"\r\n"),"latin1"));
    }
    return [build(src,path.join(t,mode+"-neutral"),reference),build(src,path.join(t,mode+"-install"),lab)];
  });
  for(let i=0;i<2;i++)assert.ok(results[0][i].bytes.equals(results[1][i].bytes),"checkout changed ZIP bytes");
  assert.ok(original.bytes.equals(results[0][0].bytes));
  const packed=unzipSync(original.bytes);
  assert.equal(JSON.parse(Buffer.from(packed["manifest.json"])).version,"0.3.32");
  assert.ok(packed["staging.js"]);
  assert.ok(packed["center-selection.js"],"The actual selection model must be in both checkout variants.");
  for(const size of [16,32,48,128])
    assert.ok(Buffer.from(unzipSync(original.bytes)[`icons/icon${size}.png`]).equals(fs.readFileSync(path.join(root,`reader/icons/icon${size}.png`))));
});
test("verify private binding against a pinned neutral ZIP checksum, not a self-declared program hash",()=>{
  const {verify}=require("../scripts/verify-reader-distribution.cjs");
  const t=fs.mkdtempSync(path.join(os.tmpdir(),"reader-bind-")),ref=build(root,path.join(t,"ref"),reference);
  const origin="https://private-reader.example.test",instance=build(root,path.join(t,"private"),origin);
  const check=bytes=>verify(bytes,ref.sum,origin,true);
  const good=check(instance.bytes);assert.equal(good.installSha256,sha(instance.bytes));assert.equal(good.referenceSha256,sha(ref.bytes));
  assert.equal(good.files,Object.keys(unzipSync(ref.bytes)).length);
  assert.ok(!JSON.stringify(good).includes(origin)&&!instance.output.includes(origin));
  assert.throws(()=>verify(instance.bytes,ref.sum,origin,false)); // reserved domain is not a production destination
  assert.throws(()=>verify(instance.bytes,ref.sum,"https://different.example.test",true));
  assert.throws(()=>verify(instance.bytes,instance.sum,origin,true));
  const noEnd=instance.bytes.subarray(0,instance.bytes.length-22);assert.throws(()=>check(noEnd));
  assert.throws(()=>check(Buffer.concat([instance.bytes,Buffer.from("tail")])));
  const corrupt=fn=>{const files=unzipSync(instance.bytes);fn(files);return zipSync(files,{level:6,mtime:new Date(2000,0,1)});};
  for(const change of [
    f=>{f["background.js"]=Buffer.concat([f["background.js"],Buffer.from("\n// Other build\n")]);},
    f=>{f["extra.txt"]=Buffer.from("unexpected member");},f=>{delete f["host.js"];},
    f=>{f["config.js"]=Buffer.from("globalThis.READER_ORIGIN=\"https://another.example.test\";\n");},
    f=>{const m=JSON.parse(Buffer.from(f["manifest.json"]));m.permissions.push("bookmarks");f["manifest.json"]=Buffer.from(JSON.stringify(m,null,2));},
    f=>{const m=JSON.parse(Buffer.from(f["manifest.json"]));m.host_permissions.push("https://extra.example.test/*");f["manifest.json"]=Buffer.from(JSON.stringify(m,null,2));},
    f=>{const m=JSON.parse(Buffer.from(f["manifest.json"]));m.content_security_policy.extension_pages+=" https://extra.example.test";f["manifest.json"]=Buffer.from(JSON.stringify(m,null,2));},
  ])assert.throws(()=>check(corrupt(change)));
});

test("two complete instance ZIPs share only the qualified program, not device grants, pairings or tasks",async()=>{
  const vm=require("node:vm"),{verify}=require("../scripts/verify-reader-distribution.cjs");
  const t=fs.mkdtempSync(path.join(os.tmpdir(),"reader-instances-")),ref=build(root,path.join(t,"ref"),reference);
  const origins=["https://a.reader.test","https://b.reader.test"],[a,b]=origins;
  const neutral=unzipSync(ref.bytes);
  const packages=origins.map((origin,i)=>{
    const pkg=build(root,path.join(t,"site-"+i),origin),files=unzipSync(pkg.bytes);
    assert.equal(verify(pkg.bytes,ref.sum,origin,true).installSha256,sha(pkg.bytes));
    assert.throws(()=>verify(pkg.bytes,ref.sum,origins[1-i],true));
    assert.deepEqual(Object.keys(files),Object.keys(neutral));
    const changed=Object.keys(files).filter(k=>!Buffer.from(files[k]).equals(neutral[k]));
    assert.deepEqual(changed.sort(),["config.js","manifest.json"]);
    const m=JSON.parse(Buffer.from(files["manifest.json"]));
    assert.equal(m.update_url,undefined);
    assert.deepEqual(m.permissions,["identity","storage","offscreen","downloads","alarms"]);
    assert.deepEqual(m.host_permissions,[origin+"/*","https://chatgpt.com/*","https://images.openai.com/*"]);
    assert.equal(sha(Buffer.from(m.key,"base64")).slice(0,32).replace(/./g,c=>String.fromCharCode(97+parseInt(c,16))),"gihbiofiiflkckcmomddkkjkoifkddfi");
    assert.ok(Object.values(neutral).every(bytes=>!Buffer.from(bytes).includes(origin)));
    return files;
  });
  const id="same-device",user="same-account",old={id,user,origin:a,refresh:"refresh-A"},calls=[],launches=[];
  const keys=["jobs","batchPlan","batchBacklog","batchMappings","destination","exportJob","importTargets","sourceLookupDevice","sourceChecks","seenWarnings","hiddenTasks"];
  const local={device:old,...Object.fromEntries(keys.map(k=>[k,["old-site-state"]])),launcherPosition:{x:0,y:1}};
  const session={access:{origin:a,device:id,token:"access-A",until:Date.now()+60000},
    pairing:{origin:a,secret:"pair-A",until:Date.now()+60000},"ticket:old":{},"frame:old":{}};
  const area=data=>({setAccessLevel:async o=>assert.equal(o.accessLevel,"TRUSTED_CONTEXTS"),
    get:async ks=>structuredClone(Object.fromEntries([].concat(ks).map(k=>[k,data[k]]))),
    set:async p=>Object.assign(data,structuredClone(p)),remove:async ks=>[].concat(ks).forEach(k=>delete data[k]),
    clear:async()=>Object.keys(data).forEach(k=>delete data[k])});
  function load(i){
    const w=vm.createContext({URL,TextEncoder,URLSearchParams,crypto:require("node:crypto").webcrypto,
      navigator:{locks:{request:(_name,fn)=>fn()},userAgent:"Chrome"},
      chrome:{storage:{local:area(local),session:area(session)},runtime:{id:"gihbiofiiflkckcmomddkkjkoifkddfi"},
        identity:{launchWebAuthFlow:async o=>{launches.push(o);throw Error("unexpected window");}}},
      fetch:async(url,opts)=>{
        calls.push({url,opts});assert.equal(new URL(url).origin,origins[i]);
        assert.equal(opts.credentials,"omit");assert.equal(opts.redirect,"error");
        if(url.endsWith("/pair/start"))return Response.json({code:"TEST",device_code:"pair-B",expires_in:300});
        if(url.endsWith("/pair/poll")){
          assert.equal(JSON.parse(opts.body).device_code,"pair-B");
          return Response.json({device_id:id,user_id:user,refresh_token:"refresh-B",access_token:"access-B",expires_in:300});
        }
        assert.equal(new URL(url).pathname,"/api/extension/v1/projects");
        assert.equal(opts.headers.Authorization,"Bearer access-"+(i?"B":"A"));return Response.json([]);
      }});
    for(const name of ["config.js","client.js"])vm.runInContext(Buffer.from(packages[i][name]).toString(),w);
    return w.ReaderClient;
  }
  const A=load(0);await A.trust;assert.equal((await A.request(id,"projects")).status,200);
  assert.deepEqual(local.jobs,["old-site-state"]);assert.equal(calls.length,1);
  assert.equal(session["frame:old"],undefined);assert.equal(session["ticket:old"],undefined);
  session["frame:A"]={};session["ticket:A"]={origin:a};
  const B=load(1);await B.trust;
  assert.deepEqual(local,{readerInstanceOrigin:b,launcherPosition:{x:0,y:1}});assert.deepEqual(session,{});
  assert.equal(await B.pair("status"),null);await assert.rejects(B.request(id,"projects"));
  for(const fn of ["confirmProject","authorizeProjects"])await assert.rejects(B[fn](old,"example"),/owner-changed/);
  assert.equal(calls.length,1);assert.equal(launches.length,0);
  await B.pair("start");session.pairing.after=0;assert.ok((await B.pair("poll")).connected);
  assert.equal((await B.request(id,"projects")).status,200);assert.equal(local.device.origin,b);
  for(const action of [()=>A.request(id,"projects"),()=>A.disconnect(),()=>A.pair("reconnect"),()=>A.connect()])
    await assert.rejects(action,/instance changed/);
  assert.equal(calls.length,4);assert.ok(!JSON.stringify(calls.slice(1)).includes("access-A"));
  assert.equal(local.device.refresh,"refresh-B");assert.equal(local.jobs,undefined);
  // Even without a persisted device, an old one-use surface grant must not survive rebinding.
  delete local.device;session["frame:other"]={};local.batchPlan={};const again=load(0);await again.trust;
  assert.deepEqual(local,{readerInstanceOrigin:a,launcherPosition:{x:0,y:1}});assert.deepEqual(session,{});
  assert.equal(calls.length,4);
});
