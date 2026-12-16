"use strict";

const assert = require("node:assert/strict");

// Each sample uses a fresh browser context. The program matrix reuses one
// private storage state captured by a real root login, so authentication
// admission is not repeatedly measured as part of update performance. Respect
// the real endpoint's bounded cooldown; never reset its database, hide rejected
// requests, or retry an update operation.
async function rehearsalLogin({ submit, wait, record }) {
  for (let attempt = 1; attempt <= 2; attempt += 1) {
    const response = await submit();
    const status = response.status();
    const header = response.headers()["retry-after"];
    const cooldown = typeof header === "string" && /^[1-9]\d{0,2}$/.test(header)
      ? Number(header) : null;
    record({ phase: "login-before-measurement", attempt, status,
      ...(status === 429 && cooldown !== null ? { retryAfterSeconds: cooldown } : {}) });
    if (status === 200) return;
    assert.equal(status, 429, "synthetic login failed before the update measurement");
    assert.ok(attempt === 1, "synthetic login still rate-limited after the prescribed cooldown");
    assert.ok(cooldown !== null && cooldown <= 301, "missing or invalid bounded login Retry-After");
    await wait(cooldown * 1000);
  }
}

module.exports = { rehearsalLogin };
