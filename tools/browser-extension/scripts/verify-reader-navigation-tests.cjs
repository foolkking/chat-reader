// A green runner process alone is not proof that every navigation case finished.
const assert=require("node:assert/strict"),fs=require("node:fs");
function verify(text){
  const completed=[...text.matchAll(/^ok (\d+) - (.+)$/gm)];
  const value=name=>Number(new RegExp(`^# ${name} (\\d+)$`,"m").exec(text)?.[1]);
  assert.match(text,/^1\.\.46$/m,"All 46 existing navigation cases must finish");
  assert.equal(completed.length,46,"Missing navigation results");
  assert.equal(new Set(completed.map(m=>m[2])).size,46,"Duplicate navigation result");
  completed.forEach((m,i)=>assert.equal(Number(m[1]),i+1));
  assert.equal(value("tests"),46);
  assert.equal(value("pass"),46);
  for(const name of ["fail","cancelled","skipped","todo"])assert.equal(value(name),0, name);
  assert.doesNotMatch(text,/^(?:not ok|Bail out!)/m);
  return {tests:46,passed:46,failed:0,skipped:0};
}
module.exports={verify};
if(require.main===module)console.log(JSON.stringify(verify(fs.readFileSync(process.argv[2],"utf8"))));
