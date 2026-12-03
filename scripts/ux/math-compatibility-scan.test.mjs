import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
const require = createRequire(new URL("../../apps/web/package.json",import.meta.url));
const ts=require("typescript");
const source=readFileSync(new URL("../../apps/web/features/rich-markdown/remark-ai-math-compatibility.ts",import.meta.url),"utf8");
function load() {
  const counts={escaped:0,bare:0,visits:0}, mod={};
  const text=source.replaceAll("source.matchAll(ESCAPED_DISPLAY_MATH)",'counted(source,ESCAPED_DISPLAY_MATH,"escaped")')
    .replaceAll("source.matchAll(BARE_BRACKET_DISPLAY)",'counted(source,BARE_BRACKET_DISPLAY,"bare")')
    .replaceAll("if (!parent.children?.length) return;",'visited(); if (!parent.children?.length) return;');
  new Function("exports","counted","visited",ts.transpileModule(text,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText)(
    mod,(s,re,k)=>{counts[k]++;return s.matchAll(re);},()=>counts.visits++);
  return {counts,transform:mod.remarkAiMathCompatibility()};
}
test("no candidate: two source scans, no candidate recursion, same tree including metadata and missing positions",()=>{
  const {counts,transform}=load(),tree={type:"root",data:{keep:"yes"},children:Array.from({length:1000},()=>({type:"paragraph",children:[{type:"text",value:"ordinary"}]}))};
  const expected=structuredClone(tree); transform(tree,{value:"ordinary table"});
  assert.deepEqual(tree,expected); assert.deepEqual(counts,{escaped:1,bare:1,visits:0});
});
test("scan counts are per transformer call, not a cross-document cache",()=>{
  const {counts,transform}=load();
  for(const source of ["\\[\nx^2\n\\]","[\n\\alpha\n]","ordinary"]) {
    const tree={type:"root",children:[{type:"paragraph",position:{start:{offset:0},end:{offset:source.length}},children:[{type:"text",value:source}]}]};
    transform(tree,{value:source});
    assert.equal(tree.children[0].type,source==="ordinary"?"paragraph":"math");
  }
  assert.equal(counts.escaped,3);assert.equal(counts.bare,3);
});
