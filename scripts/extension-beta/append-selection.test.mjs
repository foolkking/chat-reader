import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {createRequire} from "node:module";
import {test} from "node:test";

const require=createRequire(new URL("../../apps/web/package.json",import.meta.url)), ts=require("typescript");
const module={exports:{}};
new Function("module","exports",ts.transpileModule(
  readFileSync(new URL("../../apps/web/lib/append-selection.ts",import.meta.url),"utf8"),
  {compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS}}).outputText)(module,module.exports);
const s=module.exports;

test("a tab restores only a canonical, still encodable selection for the same preview",()=>{
  const source={edition:"a".repeat(64),target:"target",sources:[{ordinal:2,count:15000}],
    selection_capabilities:{ranges:true,max_ranges:1,legacy_max_indexes:2}};
  const saved={edition:source.edition,target:source.target,volume:2,count:15000,page:374,ranges:[[0,1],[14999,15000]]};
  const decode=(changes={})=>s.decodeAppendDraft(JSON.stringify({...saved,...changes}),source);
  assert.deepEqual(decode(),saved);
  assert.deepEqual(decode({ranges:[]}).ranges,[]);
  assert.deepEqual(decode({ranges:[[0,15000]]}).ranges,[[0,15000]]);
  assert.equal(s.decodeAppendDraft(null,source),null);
  for(const raw of ["","null","{","true"])assert.equal(s.decodeAppendDraft(raw,source),"invalid");
  for(const changes of [{volume:1},{target:"other"},{count:15001},{edition:"b".repeat(64)},
    {page:375},{page:-1},{page:1.5},{ranges:[[1,3],[4,6]]},
    {ranges:[[0,5],[5,6]]},{ranges:[[1,8],[2,7]]},{ranges:[[0,15001]]},{ranges:[[1]]},
    {ranges:[[-1,5]]},{ranges:[[0,"5"]]},{ranges:[[1,2,3]]},{ranges:1}])assert.equal(decode(changes),"invalid");
  assert.notEqual(s.appendDraftKey("first","session"),s.appendDraftKey("second","session"));
  assert.notEqual(s.appendDraftKey("first","session"),s.appendDraftKey("first","other"));
});

test("249/250 keep old indexes; 251 uses one range only on an advertised server",()=>{
  for(const n of [249,250])assert.deepEqual(s.appendSelectionPayload([[0,n]],false),{indexes:Array.from({length:n},(_,i)=>i)});
  assert.deepEqual(s.appendSelectionPayload([[0,251]],true),{ranges:[[0,251]],selected_count:251});
  assert.throws(()=>s.appendSelectionPayload([[0,251]],false));
});

test("all minus exclusions stays compact and merging page selections never loses order",()=>{
  const all=[[0,1_000_000_000]], next=s.removeAppendRange(all,39,41);
  assert.deepEqual(next,[[0,39],[41,1_000_000_000]]);
  assert.deepEqual(all,[[0,1_000_000_000]]);
  assert.equal(s.appendSelectedCount(next),999_999_998);
  assert.equal(s.appendSelectionHas(next,40),false);
  assert.equal(s.appendSelectionHas(next,41),true);
  assert.deepEqual(s.mergeAppendRanges([...next,[39,40],[40,41]]),all);
  assert.ok(JSON.stringify(s.appendSelectionPayload(next,true)).length<100);
});

test("old and range receipts restore the same normalized selection without expansion",()=>{
  assert.deepEqual(s.appendSelectionRanges({indexes:[4,0,1,3]}),[[0,2],[3,5]]);
  const ranges=s.appendSelectionRanges({ranges:[[0,200],[200,1000]],selected_count:1000});
  assert.deepEqual(ranges,[[0,1000]]);
  assert.equal(s.equalAppendRanges(ranges,[[0,1000]]),true);
  assert.equal(s.equalAppendRanges(ranges,[[0,999]]),false);
});

test("the sparse encoding budget is not a total-message cap; no automatic multi-submit",()=>{
  const sparse=Array.from({length:4096},(_,i)=>[i*2,i*2+1]);
  assert.equal(s.appendSelectionPayload(sparse,true).selected_count,4096);
  assert.throws(()=>s.appendSelectionPayload([...sparse,[8192,8193]],true));
  assert.equal(s.appendSelectionPayload([[0,10_000_000]],true).selected_count,10_000_000);
  assert.throws(()=>s.mergeAppendRanges([[0,0]]));
  assert.throws(()=>s.mergeAppendRanges([[0,Number.MAX_SAFE_INTEGER+1]]));
});

test("capacity mode accepts sparse selections while itemized budgets and legacy capability stay enforced",()=>{
  const sparse=Array.from({length:15000},(_,i)=>[i*2,i*2+1]);
  const payload=s.appendSelectionPayload(sparse,true,{max_ranges:0,legacy_max_indexes:0});
  assert.deepEqual(payload,{ranges:sparse,selected_count:15000});
  assert.throws(()=>s.appendSelectionPayload(sparse,true,{max_ranges:14999,legacy_max_indexes:0}));
  assert.throws(()=>s.appendSelectionPayload([[0,15000]],false,{max_ranges:0,legacy_max_indexes:0}));
  const high=Number.MAX_SAFE_INTEGER;
  assert.equal(s.appendSelectedCount([[0,2],[high-1,high]]),3);
  const contiguous=[[100000,100250]];
  assert.deepEqual(s.appendSelectionPayload(contiguous,true),{ranges:contiguous,selected_count:250});
  assert.equal(s.appendSelectionPayload(contiguous,false).indexes.length,250);
});

test("range limits cannot reject an independently valid index selection",()=>{
  const sparse=[[0,1],[2,3]];
  const limits={max_ranges:1,legacy_max_indexes:2};
  for(const supports of [true,false]){
    assert.deepEqual(s.appendSelectionPayload(sparse,supports,limits),{indexes:[0,2]});
    assert.throws(()=>s.appendSelectionPayload([...sparse,[4,5]],supports,limits));
  }
  const wide=[[0,260],[262,263]];
  assert.equal(s.appendSelectionPayload(wide,true,{...limits,legacy_max_indexes:261}).indexes.length,261);
  assert.deepEqual(s.appendSelectionPayload(wide,true,{...limits,max_ranges:0}).ranges,wide);
});
