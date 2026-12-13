const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {JSDOM}=require('jsdom'),repo=path.resolve(__dirname,'..'),tick=()=>new Promise(r=>setTimeout(r,0));
async function fixture({complete=true,empty=false,readHook}={}){
  const dom=new JSDOM('<main></main>',{url:'https://chatgpt.com/c/switch-regression',runScripts:'outside-only',pretendToBeVisual:true}),w=dom.window;
  const roots=[],observers=[],messages=[],errors=[],calls={reads:0,samples:0,visible:0,layout:0,chapters:0,jumps:0};let revision=1,busy=false;
  const attach=w.Element.prototype.attachShadow,MO=w.MutationObserver;
  w.Element.prototype.attachShadow=function(o){const r=attach.call(this,o);roots.push(r);return r;};
  w.MutationObserver=class extends MO{constructor(fn){super(fn);observers.push(this);}};
  w.addEventListener('error',e=>errors.push(e.error?.message));
  w.chrome={runtime:{id:'synthetic',getURL:p=>'chrome-extension://synthetic/'+p,onMessage:{addListener(){}},sendMessage:async m=>{messages.push(m);return m.kind==='frame-ticket'?{ticket:'a'.repeat(36)}:{};}}};
  for(const f of ['extension/source-dom.js',...['routes','glyphs','progress','surface-state','page-index','outline-tree','overlay'].map(n=>'reader/'+n+'.js')])w.eval(fs.readFileSync(path.join(repo,f),'utf8'));
  const data=empty?[]:[{id:'q',role:'user',title:'Stable question'},{id:'a',role:'assistant',title:'Stable answer'}],index=w.ReaderPageIndex;
  index.domRows=()=>data;index.sample=()=>{calls.samples++;return revision;};index.visible=()=>{calls.visible++;return 'a';};index.currentSection=()=>({id:'a'});
  index.layout=()=>{calls.layout++;return {height:900,edge:800,top:0,compact:false};};index.observeLayout=fn=>fn(index.layout());
  index.jump=async()=>{calls.jumps++;return {ok:true,kind:'message'};};
  w.ReaderOverlay({busy:()=>busy,read:async ctl=>{calls.reads++;if(readHook)await readHook(ctl,calls.reads);return {rows:data,complete,loadBody:async()=>'',loadChapters:async()=>{calls.chapters++;return [{text:'Section',level:2}];}};}});
  await w.ReaderOpenWorkspace('outline');await tick();await w.ReaderOpenLibrary();
  const root=roots[0],frames=new Map();let raf=1000;
  w.requestAnimationFrame=fn=>{frames.set(++raf,fn);return raf;};w.cancelAnimationFrame=id=>frames.delete(id);
  const flush=async()=>{for(const [id,fn]of [...frames]){frames.delete(id);fn();}await tick();await tick();};
  return {w,root,calls,messages,flush,frames,setRevision:n=>{revision=n;},setBusy:b=>{busy=b;},
    close(){w.ReaderCloseOverlay();observers.forEach(o=>o.disconnect());w.close();assert.deepEqual(errors,[]);}};
}
test('warm navigation shows the retained tree before source validation or geometry work',async()=>{
  const f=await fixture();try{
    const tree=f.root.querySelector('[role=tree]'),row=f.root.querySelector('[role=treeitem]'),before={...f.calls};
    const opened=f.w.ReaderOpenWorkspace('outline');
    assert.equal(f.root.querySelector('.work').hidden,false);
    assert.equal(f.root.querySelector('[role=tree]'),tree);assert.equal(f.root.querySelector('[role=treeitem]'),row);
    assert.equal(f.calls.samples,before.samples,'Showing a cached tab must not synchronously drain the source observer.');
    assert.equal(f.calls.visible,before.visible);assert.equal(f.calls.layout,before.layout);
    await f.flush();await opened;assert.ok(f.calls.samples>before.samples,'Source changes still get checked after paint.');
    assert.equal(f.calls.reads,1);assert.equal(f.calls.chapters,1);
  }finally{f.close();}
});
test('partial and empty completed indexes survive warm switches without restarting a whole source read',async()=>{
  for(const options of [{complete:false},{empty:true}]){
    const f=await fixture(options);try{
      const tree=f.root.querySelector('[role=tree]');
      for(let i=0;i<3;i++){const opened=f.w.ReaderOpenWorkspace('outline');await f.flush();await opened;await f.w.ReaderOpenLibrary();}
      assert.equal(f.calls.reads,1);assert.equal(f.root.querySelector('[role=tree]'),tree);
      if(!options.empty)assert.equal(f.calls.chapters,1);
    }finally{f.close();}
  }
});
test('returning to an unchanged reading position does not rescan all mounted messages',async()=>{
  const f=await fixture();try{
    const before=f.calls.visible;const opened=f.w.ReaderOpenWorkspace('outline');await f.flush();await opened;
    assert.equal(f.calls.visible,before);
    await f.w.ReaderOpenLibrary();f.w.dispatchEvent(new f.w.Event('scroll'));
    const moved=f.w.ReaderOpenWorkspace('outline');await f.flush();await moved;
    assert.ok(f.calls.visible>before,'Scrolling the transcript while in Library must invalidate the reading position.');
  }finally{f.close();}
});
test('rapid switches and close revoke deferred outline work; same selected tab is a no-op',async()=>{
  const f=await fixture();try{
    const before={...f.calls};const first=f.w.ReaderOpenWorkspace('outline');await f.w.ReaderOpenLibrary();
    await f.flush();await first;assert.equal(f.calls.samples,before.samples);assert.equal(f.frames.size,0);
    const second=f.w.ReaderOpenWorkspace('outline');f.w.ReaderCloseOverlay();await f.flush();await second;
    assert.equal(f.calls.samples,before.samples);
    const reopened=f.w.ReaderOpenWorkspace('outline');await f.flush();await reopened;
    const stable={...f.calls};await f.w.ReaderOpenWorkspace('outline');await f.flush();assert.deepEqual(f.calls,stable);
  }finally{f.close();}
});
test('a changed branch cannot navigate using the retained tree before deferred validation',async()=>{
  const f=await fixture();try{
    f.setRevision(2);const opened=f.w.ReaderOpenWorkspace('outline');
    f.root.querySelector('[role=treeitem]').onclick({isTrusted:true,stopPropagation(){}});await tick();
    assert.equal(f.calls.jumps,0);assert.match(f.root.querySelector('.status').textContent,/changed|变化/);
    await f.flush();await opened;
  }finally{f.close();}
});
test('an explicit retry remains available for a retained partial outline',async()=>{
  const f=await fixture({complete:false});try{
    const opened=f.w.ReaderOpenWorkspace('outline');await f.flush();await opened;
    const retry=f.root.querySelectorAll('.feedback button')[1];assert.equal(retry.hidden,false);
    retry.onclick({isTrusted:true});await tick();await tick();assert.equal(f.calls.reads,2);
  }finally{f.close();}
});
test('a source read interrupted by a view switch stays resumable without restarting on each return',async()=>{
  let signal,finish;
  const f=await fixture({complete:false,readHook:(ctl,n)=>{if(n===2){signal=ctl.signal;return new Promise(r=>{finish=r;});}}});
  try{
    const first=f.w.ReaderOpenWorkspace('outline');await f.flush();await first;
    f.root.querySelectorAll('.feedback button')[1].onclick({isTrusted:true});await tick();assert.equal(f.calls.reads,2);
    const retained=f.root.querySelector('[role=tree]');await f.w.ReaderOpenLibrary();assert.equal(signal.aborted,true);
    finish();await tick();const returned=f.w.ReaderOpenWorkspace('outline');await f.flush();await returned;
    assert.equal(f.calls.reads,2);assert.equal(f.root.querySelector('[role=tree]'),retained);
    assert.equal(f.root.querySelectorAll('.feedback button')[0].hidden,true);
    const retry=f.root.querySelectorAll('.feedback button')[1];assert.equal(retry.hidden,false);
    retry.onclick({isTrusted:true});await tick();assert.equal(f.calls.reads,3);
  }finally{finish?.();f.close();}
});
test('route changes revoke pending activation and capture stays ahead of warm outline checks',async()=>{
  const f=await fixture();try{
    f.setBusy(true);const before=f.calls.samples,pending=f.w.ReaderOpenWorkspace('outline');await f.flush();await pending;
    assert.equal(f.calls.samples,before);assert.match(f.root.querySelector('.status').textContent,/Saving|保存/);
    f.setBusy(false);await f.w.ReaderOpenLibrary();const late=f.w.ReaderOpenWorkspace('outline');
    f.w.history.pushState({},'','/c/next-synthetic');f.w.dispatchEvent(new f.w.PopStateEvent('popstate'));
    await f.flush();await late;assert.equal(f.calls.reads,1);assert.equal(f.root.querySelector('[role=tree]'),null);
    assert.equal(f.root.querySelector('iframe'),null);assert.equal(f.frames.size,0);
  }finally{f.close();}
});
test('render-only changes while hidden refresh the reading marker without rebuilding the source',async()=>{
  const f=await fixture();try{
    const index=f.w.ReaderPageIndex;let renderVersion=1;index.renderRevision=()=>renderVersion;
    let opened=f.w.ReaderOpenWorkspace('outline');await f.flush();await opened;
    await f.w.ReaderOpenLibrary();const before=f.calls.visible;renderVersion++;
    opened=f.w.ReaderOpenWorkspace('outline');await f.flush();await opened;
    assert.ok(f.calls.visible>before);assert.equal(f.calls.reads,1);
  }finally{f.close();}
});
test('warm view changes keep outline scroll, search input and rendered result identity',async()=>{
  const f=await fixture();try{
    let opened=f.w.ReaderOpenWorkspace('outline');await f.flush();await opened;
    const list=f.root.querySelector('.list'),tree=f.root.querySelector('[role=tree]');list.scrollTop=210;
    await f.w.ReaderOpenLibrary();opened=f.w.ReaderOpenWorkspace('outline');await f.flush();await opened;
    assert.equal(list.scrollTop,210);assert.equal(f.root.querySelector('[role=tree]'),tree);
    f.root.querySelectorAll('nav button')[2].onclick({isTrusted:true});
    const query=f.root.querySelector('input[type=search]');query.value='Retained query';list.scrollTop=35;
    const contents=[...list.childNodes];await f.w.ReaderOpenLibrary();opened=f.w.ReaderOpenWorkspace('outline');await f.flush();await opened;
    assert.equal(query.value,'Retained query');assert.equal(query.closest('.find').hidden,false);assert.equal(list.scrollTop,35);
    assert.deepEqual([...list.childNodes],contents);assert.equal(f.calls.reads,1);
  }finally{f.close();}
});
