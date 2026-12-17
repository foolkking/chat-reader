"use strict";
const assert = require("node:assert/strict");

function createLoginFlow(source) {
  assert.equal(typeof source, "string", "updater browser source is required");
  const begin = source.indexOf('  await rehearsalLogin({');
  const end = source.indexOf('  const noOrigin=', begin);
  assert.ok(begin > 0 && end > begin, "actual updater login flow must be present");
  const loginFlow = source.slice(begin, end);
  const enclosingBranch = /\n[ \t]*}\s*$/.exec(loginFlow);
  assert.ok(enclosingBranch, "login flow must end before its enclosing branch closes");
  return new (Object.getPrototypeOf(async function() {}).constructor)(
    "p", "origin", "credential", "rehearsalLogin", "delay", "console",
    loginFlow.slice(0, -enclosingBranch[0].length),
  );
}

module.exports = { createLoginFlow };
