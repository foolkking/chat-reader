const test=require("node:test"),assert=require("node:assert/strict");
const {verify}=require("../scripts/verify-reader-navigation-tests.cjs");
const report=n=>Array.from({length:n},(_,i)=>`ok ${i+1} - case ${i+1}`).join("\n")+
  `\n1..${n}\n# tests ${n}\n# pass ${n}\n# fail 0\n# cancelled 0\n# skipped 0\n# todo 0\n`;
test("navigation gate accepts all original completed cases",()=>assert.equal(verify(report(46)).passed,46));
test("a successful process with nine absent cases cannot pass navigation qualification",()=>{
  assert.throws(()=>verify(report(37)));
  assert.throws(()=>verify(report(46).replace("ok 46 - case 46\n","")));
});
test("navigation qualification rejects skips, failures and duplicate results",()=>{
  for(const mutation of [
    s=>s.replace("# skipped 0","# skipped 1"),
    s=>s.replace("# fail 0","# fail 1"),
    s=>s.replace("# cancelled 0","# cancelled 1"),
    s=>s.replace("ok 46 - case 46","ok 46 - case 1"),
    s=>s.replace("ok 46 - case 46","not ok 46 - case 46"),
  ])assert.throws(()=>verify(mutation(report(46))));
});
