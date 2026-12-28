const test=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {JSDOM}=require("jsdom"),tick=()=>new Promise(r=>setTimeout(r,0));
async function fixture(state="save",flags={}){
  const dom=new JSDOM("<main></main>",{url:"https://chatgpt.com/c/synthetic",runScripts:"outside-only",pretendToBeVisual:true}),w=dom.window;
  Object.defineProperty(w.navigator,"language",{value:"zh-CN"});
  const observers=[],Observer=w.MutationObserver;
  w.MutationObserver=class extends Observer{constructor(cb){super(cb);observers.push(this);}};
  let shadow,opened=0,captures=0,response={ok:true},notify;
  const attach=w.Element.prototype.attachShadow;
  w.Element.prototype.attachShadow=function(o){return shadow=attach.call(this,o);};
  const requests=[];
  w.chrome={runtime:{sendMessage:async m=>{requests.push(m.kind);return m.kind==="source-state"?{state,...flags}:response;},
    connect:()=>({onMessage:{addListener(fn){notify=fn;}},onDisconnect:{addListener(){}},disconnect(){}}),
    onMessage:{addListener(){}}}};
  w.ReaderPageIndex={sample:()=>"",subscribe:()=>()=>{},layout:()=>({height:800}),observeLayout(){}};
  w.ReaderOpenLibrary=()=>{opened++;};
  for(const name of ["glyphs","progress","source-control"])w.eval(fs.readFileSync(path.join(__dirname,"../reader",name+".js"),"utf8"));
  w.ReaderSourceControl({pathId:()=>"synthetic",capture:async()=>{captures++;},cancel(){}});
  await tick();
  const menu=()=>{shadow.querySelector(".toggle").onclick({isTrusted:true});return [...shadow.querySelector(".menu").children];};
  return {w,shadow,menu,requests,captures:()=>captures,opened:()=>opened,response:r=>response=r,
    refresh:next=>{state=next;return notify({});},
    close:()=>{for(const observer of observers)observer.disconnect();w.close();}};
}
test("a late save receipt keeps the hide button and its focus through a menu update",async()=>{
  const f=await fixture("save",{manualLookup:true});try{
    const buttons=f.menu(),hide=buttons.find(b=>b.textContent==="在此对话隐藏悬浮条");
    const find=buttons.find(b=>b.textContent==="查找已存版本");
    hide.focus();await f.refresh("saved");
    assert.equal(find.isConnected,false);
    assert.ok(f.shadow.querySelector("[data-open-saved]"));
    assert.equal(hide.isConnected,true);
    assert.equal(f.shadow.activeElement,hide);
    hide.onclick({isTrusted:true});
    assert.ok(f.shadow.host.hasAttribute("data-concealed"));
    f.shadow.querySelector(".restore button").onclick({isTrusted:true});
    assert.equal(f.shadow.host.hasAttribute("data-concealed"),false);
    assert.equal(f.shadow.activeElement,f.shadow.querySelector(".toggle"));
    f.menu();await f.refresh("reconnect");
    assert.ok(f.shadow.querySelector(".menu").hidden);
    assert.equal(f.shadow.activeElement,f.shadow.querySelector(".toggle"));
  }finally{f.close();}
});
test("menu keeps distinct tasks and not duplicated save, discovery, library or hide commands",async()=>{
  for(const state of ["save","update","current","partial","connect"]){
    const f=await fixture(state);try{
      const labels=f.menu().map(b=>b.textContent);
      for(const word of ["增量更新","查找已存","在资料库查看","隐藏按钮"])assert(!labels.some(s=>s.includes(word)),state+word);
      assert(labels.includes("批量导入…"));
      assert.equal(labels.includes("打开已存版本"),["update","partial"].includes(state));
      assert.equal(labels.includes("连接 Reader"),state==="connect");
      assert.equal(f.captures(),0);
      f.shadow.dispatchEvent(new f.w.KeyboardEvent("keydown",{key:"Escape",bubbles:true}));
      assert.equal(f.shadow.querySelector(".menu").hidden,true);
      assert.equal(f.shadow.activeElement,f.shadow.querySelector(".toggle"));
    }finally{f.close();}
  }
});
test("one-off lookup requires a private unknown source and never captures or automatically opens it",async()=>{
  const f=await fixture("save",{manualLookup:true});try{
    const find=f.menu().find(b=>b.textContent==="查找已存版本");
    assert(find);find.onclick({isTrusted:false});assert(!f.requests.includes("find-saved"));
    f.response({state:"previous"});find.onclick({isTrusted:true});await tick();
    assert.deepEqual(f.requests.filter(k=>k!=="source-state"),["find-saved"]);
    assert.equal(f.captures(),0);
    assert.equal(f.shadow.activeElement.textContent,"打开已存版本");
    assert.equal(f.shadow.querySelector(".toggle").getAttribute("aria-expanded"),"true");
    assert.match(f.shadow.querySelector(".main").textContent,/检查并更新/);
    f.shadow.activeElement.onclick({isTrusted:true});await tick();
    assert.equal(f.requests.at(-1),"open-saved");
  }finally{f.close();}
});
test("one-off lookup failure preserves destination selection and a new lookup",async()=>{
  const f=await fixture("destination",{manualLookup:true});try{
    for(const response of [{state:"not-found"},{error:"offline"}]){
      f.response(response);
      f.menu().find(b=>b.textContent==="查找已存版本").onclick({isTrusted:true});await tick();
      assert.equal(f.shadow.querySelector(".main").textContent,"选择保存位置");
      assert.equal(f.shadow.querySelector('.menu[role="status"]').hidden,false);
    }
    assert.equal(f.captures(),0);
  }finally{f.close();}
});
test("batch failure returns actionable feedback and does not silently disappear",async()=>{
  const f=await fixture();try{
    f.response({ok:false});
    f.menu().find(b=>b.textContent==="批量导入…").onclick({isTrusted:true});await tick();
    const note=f.shadow.querySelector('.menu[role="status"]');
    assert.equal(note.hidden,false);assert(note.textContent.length>0);assert.equal(f.captures(),0);
    assert(f.shadow.host.isConnected);
  }finally{f.close();}
});
test("partial save uses the same main capture action instead of a removed menu-only escape",async()=>{
  const f=await fixture("partial");try{
    f.shadow.querySelector(".main").onclick({isTrusted:true});await tick();
    assert.equal(f.captures(),1);assert.equal(f.opened(),0);
  }finally{f.close();}
});
test("an unavailable saved link does not erase the verified update action",async()=>{
  const f=await fixture("update");try{
    f.response({error:"unavailable"});
    f.menu().find(b=>b.textContent==="打开已存版本").onclick({isTrusted:true});await tick();
    assert.match(f.shadow.querySelector(".main").textContent,/更新/);
    assert.equal(f.shadow.querySelector('.menu[role="status"]').hidden,false);
    assert.equal(f.captures(),0);
  }finally{f.close();}
});
test("an excerpt receipt keeps its own action without trapping the whole-source save",async()=>{
  for(const state of ["append-ready","append-complete","append-partial","append-review","append-processed"]){
    const f=await fixture(state);try{
      const save=f.menu().find(b=>b.textContent==="保存或更新当前对话");assert(save,state);
      save.onclick({isTrusted:true});await tick();assert.equal(f.captures(),1);
    }finally{f.close();}
  }
});
