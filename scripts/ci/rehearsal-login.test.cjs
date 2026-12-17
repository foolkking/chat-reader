"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { rehearsalLogin } = require("./rehearsal-login.cjs");
const { createLoginFlow } = require("./rehearsal-login-source.cjs");
const browserLoginSource = fs.readFileSync(path.join(__dirname, "update-lab-browser.cjs"), "utf8");
const reply = (status, retryAfter) => ({ status: () => status, headers: () => ({ "retry-after": retryAfter }) });
function fixture(replies) {
  const events = [], waits = []; let calls = 0;
  return { events, waits, calls: () => calls, run: () => rehearsalLogin({
    submit: async () => { const response = replies[calls++]; assert.ok(response); return response; },
    wait: async ms => { waits.push(ms); }, record: event => events.push(event),
  }) };
}
test("the browser acceptance flow extracted from the real updater rehearsal compiles", () => {
  assert.equal(typeof createLoginFlow(browserLoginSource), "function");
});
test("normal login is measured once without waiting", async () => {
  const f = fixture([reply(200)]); await f.run();
  assert.equal(f.calls(), 1); assert.deepEqual(f.waits, []);
  assert.deepEqual(f.events, [{ phase: "login-before-measurement", attempt: 1, status: 200 }]);
});
test("an explicit 429 is retained and its exact server cooldown precedes one fresh login", async () => {
  const f = fixture([reply(429, "32"), reply(200)]); await f.run();
  assert.equal(f.calls(), 2); assert.deepEqual(f.waits, [32000]);
  assert.deepEqual(f.events.map(e => e.status), [429, 200]);
  assert.equal(f.events[0].retryAfterSeconds, 32);
});
for (const status of [401, 403, 409, 500, 503]) test(`login ${status} is never retried or treated as authenticated`, async () => {
  const f = fixture([reply(status, "32")]); await assert.rejects(f.run(), /login failed/);
  assert.equal(f.calls(), 1); assert.deepEqual(f.waits, []);
});
for (const header of [undefined, "0", "-1", "1.5", "302", "9999", "1e2", " 2", "Wed, 09 Dec 2026 00:00:00 GMT"])
  test(`untrusted cooldown ${String(header)} fails closed`, async () => {
    const f = fixture([reply(429, header)]); await assert.rejects(f.run(), /Retry-After/);
    assert.equal(f.calls(), 1); assert.deepEqual(f.waits, []);
  });
test("a second throttle fails and remains in the evidence", async () => {
  const f = fixture([reply(429, "1"), reply(429, "1")]); await assert.rejects(f.run(), /still rate-limited/);
  assert.equal(f.calls(), 2); assert.deepEqual(f.waits, [1000]); assert.equal(f.events.length, 2);
});
test("unknown network outcome is not replayed", async () => {
  let calls = 0;
  await assert.rejects(rehearsalLogin({ submit: async () => { calls++; throw Error("disconnected"); },
    wait: async () => assert.fail(), record: () => assert.fail() }), /disconnected/);
  assert.equal(calls, 1);
});
