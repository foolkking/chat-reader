const test=require("node:test"),assert=require("node:assert/strict");
require("../reader/static-dom.js");
const row={id:"answer",role:"assistant",nativeWidgets:[{index:2,kind:"TIDE"}]};
function fixture(){
 const block={getAttribute:k=>k==="data-conversation-learning-type"?"TIDE":null,matches:()=>false,querySelector:()=>null,closest:()=>null};
 const message={querySelectorAll:()=>[block]};
 const source={mounted:()=>[message],idOf:()=>row.id,roleOf:()=>row.role,pending:()=>false,visible:()=>true};
 return {block,message,source};
}
test("native capture refuses unmounted, hidden, pending, role-mismatched or duplicated message containers",async()=>{
 for(const alter of [
   s=>({...s,mounted:()=>[]}),s=>({...s,mounted:()=>[...s.mounted(),...s.mounted()]}),
   s=>({...s,idOf:()=>"other"}),s=>({...s,roleOf:()=>"user"}),s=>({...s,pending:()=>true}),s=>({...s,visible:()=>false})
 ]){
   const {source}=fixture();assert.deepEqual(await ReaderStaticDOM.capture(row,alter(source)),[{index:2,missing:true}]);
 }
});
test("unknown and duplicate native kinds cannot be matched by DOM order",async()=>{
 const {source}=fixture();
 assert.deepEqual(await ReaderStaticDOM.capture({...row,nativeWidgets:[{index:0,kind:""}]},source),[{index:0,missing:true}]);
 assert.deepEqual(await ReaderStaticDOM.capture({...row,nativeWidgets:[{index:0,kind:"TIDE"},{index:1,kind:"TIDE"}]},source),
   [{index:0,missing:true},{index:1,missing:true}]);
});
test("native cancellation and branch changes propagate, never becoming partial success",async()=>{
 const {source}=fixture(),controller=new AbortController();controller.abort();
 await assert.rejects(ReaderStaticDOM.capture(row,source,{signal:controller.signal}),{name:"AbortError"});
 await assert.rejects(ReaderStaticDOM.capture(row,source,{check:()=>{throw Error("changed");}}),/changed/);
});
test("a hidden direct save waits only for a missing native widget and remains cancellable; batch keeps its partial result",async()=>{
 const {readFileSync}=require("node:fs"),vm=require("node:vm"),document=new EventTarget();
 document.visibilityState="hidden";
 const env=vm.createContext({document,location:{pathname:"/c/synthetic"},performance});
 vm.runInContext(readFileSync(require.resolve("../reader/static-dom.js"),"utf8"),env);
 const source={mounted:()=>[]},controller=new AbortController(),waiting=Promise.withResolvers();
 const direct=env.ReaderStaticDOM.session(source,{signal:controller.signal,waitForForeground:true,
   progress:p=>{if(p.waiting)waiting.resolve();}});
 const inProgress=direct.capture(row);await waiting.promise;
 const batch=env.ReaderStaticDOM.session(source,{signal:new AbortController().signal});
 assert.equal((await batch.capture(row))[0].missing,true);await batch.close();
 controller.abort();await assert.rejects(inProgress,{name:"AbortError"});await direct.close();
 const stale=new AbortController();let changed=false;
 const invalidated=env.ReaderStaticDOM.session(source,{signal:stale.signal,waitForForeground:true,
   check:()=>{if(changed)throw Error("branch changed");},progress:p=>{if(p.waiting)queueMicrotask(()=>{
     changed=true;document.visibilityState="visible";document.dispatchEvent(new Event("visibilitychange"));
   });}});
 await assert.rejects(invalidated.capture(row),/branch changed/);await invalidated.close();
});
