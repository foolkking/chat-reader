const test=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs'),path=require('node:path');
const {webcrypto}=require('node:crypto'),{MessageChannel}=require('node:worker_threads');
const pixel=()=>Uint8Array.from(Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jPdsAAAAASUVORK5CYII=','base64')).buffer;
function harness(draw,{invalid=false}={}){
  let frames=0,port,frameSignal;
  const context={crypto:webcrypto,TextEncoder,ArrayBuffer,Uint8Array,DataView,AbortController,DOMException,MessageChannel,
    setTimeout,clearTimeout,setInterval,clearInterval,chrome:{runtime:{getURL:s=>s}},
    ReaderStaticRaster:{draw:(packet,opts)=>{frameSignal=opts.signal;return draw(packet,opts);}},
    document:{createElement:()=>({dataset:{},style:{},setAttribute(){},remove(){frames--;},
      contentWindow:{postMessage(data,origin,ports){
        port=ports[0];port.onmessage=({data})=>{
          port.postMessage({part:{kind:'card',md:'Readable words',...(data.shot||{}),missing:!!data.failed}},data.shot?[data.shot.png]:[]);
          port.postMessage({done:true,missing:!!data.failed});
        };
        port.postMessage({raster:{id:invalid?'bad':1,kind:'card',html:'<div>Static only</div>'}});
      }}}),documentElement:{append(frame){frames++;queueMicrotask(()=>frame.onload());}}}};
  vm.createContext(context);vm.runInContext(fs.readFileSync(path.join(__dirname,'../reader/static-capture.js'),'utf8'),context);
  return {capture:(opts={})=>context.ReaderStatic.capture({id:'synthetic',dil:{code:'source-private',fallbackMarkdown:'Fallback'}},opts),
    get frames(){return frames;},get signal(){return frameSignal;},close:()=>port?.close()};
}
test('private raster reply becomes an owned PNG, with no compiler program passed to the layout adapter',async()=>{
  const h=harness(async packet=>{assert.deepEqual(Object.keys(packet).sort(),['html','id','kind']);return {png:pixel()};});
  try{
    const stored=[];const result=await h.capture({store:async(p,b)=>stored.push(b.length)});
    assert.equal(stored.length,1);assert(!result.missing);assert.match(result.body,/Readable words/);assert.equal(h.frames,0);assert(h.signal.aborted);
  }finally{h.close();}
});
test('raster rejection remains an explicit partial result, never a successful missing image',async()=>{
  const h=harness(async()=>{throw Error('layout');});
  try{const result=await h.capture({store:()=>assert.fail()});assert(result.missing);assert.match(result.body,/Interactive preview unavailable/);assert.equal(h.frames,0);}
  finally{h.close();}
});
test('cancellation aborts in-flight raster work and late pixels cannot be stored',async()=>{
  let release,started;const began=new Promise(ok=>started=ok);
  const h=harness(()=>{started();return new Promise(ok=>release=ok);}),control=new AbortController();
  try{
    const value=h.capture({signal:control.signal,store:()=>assert.fail('late result stored')});await began;control.abort();
    await assert.rejects(value,{name:'AbortError'});assert(h.signal.aborted);assert.equal(h.frames,0);
    release({png:pixel()});await new Promise(ok=>setImmediate(ok));assert.equal(h.frames,0);
  }finally{h.close();}
});
test('invalid private raster request is rejected without executing or storing anything',async()=>{
  const h=harness(()=>assert.fail('invalid request drawn'),{invalid:true});
  try{const r=await h.capture({store:()=>assert.fail()});assert(r.missing);assert.equal(h.frames,0);}
  finally{h.close();}
});
test('layout context cannot execute scripts or request network resources, and is packaged on both save surfaces',()=>{
  const read=file=>fs.readFileSync(path.join(__dirname,'..',file),'utf8');
  const source=read('reader/static-raster.js');
  assert.match(source,/setAttribute\("sandbox","allow-same-origin"\)/);
  assert.doesNotMatch(source,/setAttribute\("sandbox",[^\n]*allow-scripts/);
  assert.match(source,/script-src 'none'/);assert.match(source,/connect-src 'none'/);assert.match(source,/img-src data:;/);
  assert.match(source,/template\.innerHTML=packet\.html/);assert.doesNotMatch(source,/frame\.srcdoc=packet|\beval\(|\bFunction\(/);
  for(const file of ['reader/host.html','reader/center.html'])assert(read(file).indexOf('static-raster.js')<read(file).indexOf('static-capture.js'));
});
