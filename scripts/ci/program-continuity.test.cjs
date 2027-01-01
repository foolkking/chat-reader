const { test } = require("node:test");
const assert = require("node:assert/strict");
const { setTimeout: delay } = require("node:timers/promises");
const { probe, summarize, startContinuity } = require("./program-continuity.cjs");

test("a slow response is reported even without observed failures", () => {
  const records = [{ begin: 0, end: 5 }, { begin: 10, end: 320 }, { begin: 330, end: 333 }];
  assert.deepEqual(summarize(records.map(r => ({ ...r, ok: true })), 5), {
    samples: 3, failures: 0, gaps: 0, max_latency_ms: 310, max_success_interval_ms: 315,
    longest_interruption_upper_ms: 0, last_good_ms: null, first_recovered_ms: null,
  });
});

test("multiple gaps retain the longest bracket and refuse open intervals", () => {
  const samples = [true, false, false, true, false, true].map((ok, i) =>
    ({ begin: i * 10, end: i * 10 + 3, ok }));
  assert.deepEqual(summarize(samples, 4), {
    samples: 6, failures: 3, gaps: 2, max_latency_ms: 3, max_success_interval_ms: 30,
    longest_interruption_upper_ms: 33, last_good_ms: -1, first_recovered_ms: 29,
  });
  assert.throws(() => summarize(samples.slice(1), 0));
  assert.throws(() => summarize(samples.slice(0, -1), 0));
  assert.throws(() => summarize([samples[0], samples.at(-1)], 0));
});

test("only transport and gateway interruptions are measured as availability gaps", async () => {
  let closed = 0;
  const response = status => async () => ({ status: () => status, json: async () => ({}),
    dispose: async () => closed++ });
  for (const status of [502, 503, 504]) assert.equal((await probe(response(status))).ok, false);
  assert.equal((await probe(async () => { throw Error("read ECONNRESET"); })).ok, false);
  for (const status of [302, 401, 403, 404, 429, 500]) await assert.rejects(probe(response(status)));
  await assert.rejects(probe(async () => { throw Error("bad request"); }), /bad request/);
  await assert.rejects(probe(response(200), () => assert.fail("bad payload")), /bad payload/);
  assert.equal(closed, 10);
});

function fixture(action = "rollback") {
  const record = { id: "fixture-id", messages: [{ id: "first", body: "private-marker" }] };
  const state = { offsets: [], reads: [], stale: false, wrong: false };
  const response = (body, status = 200) => ({ status: () => status, json: async () => body, dispose: async () => {} });
  const request = {
    async get(path, options) {
      if (path.endsWith("/reading-position")) {
        assert.equal(options.maxRetries, 0);
        assert.equal(options.maxRedirects, 0);
        state.reads.push(state.saved?.scroll_offset);
        return response({ position: state.stale ? null : state.saved }, state.readStatus);
      }
      return response({ items: [{ id: "first", current_version: {
        display_text: state.wrong ? "changed" : record.messages[0].body,
      } }] });
    },
    async put(path, options) {
      assert.ok(path.endsWith("/reading-position"));
      assert.equal(options.maxRetries, 0);
      state.offsets.push(options.data.scroll_offset);
      const mode = state.mode;
      if (mode === "not-received") return response(null, 503);
      state.saved = { ...options.data, conversation_id: record.id };
      if (mode === "reply-lost") throw Error("read ECONNRESET");
      return response(state.saved);
    },
  };
  return { state, start: () => startContinuity(request, "https://localhost", record, action) };
}

test("separate, sequential position writes are read back and only counts and times escape", async () => {
  const { start, state } = fixture();
  const monitor = await start();
  const begin = performance.now();
  await delay(230);
  const metrics = await monitor.finish(begin);
  assert.ok(metrics.read.samples >= 3);
  assert.equal(metrics.read.samples, metrics.write.samples);
  assert.deepEqual(state.offsets, state.offsets.map((_, i) => 100001 + i));
  assert.doesNotMatch(JSON.stringify(metrics), /private-marker|fixture-id/);
  await monitor.stop();
});

test("lost position or a changed Reader response fails even with HTTP 200", async () => {
  const { start, state } = fixture();
  const monitor = await start();
  state.stale = true;
  await assert.rejects(monitor.finish(performance.now()), /Reading position/);
  state.wrong = true;
  await assert.rejects(start(), /Reader message/);
});

for (const action of ["apply", "rollback"]) {
  test(`${action} verifies the last acknowledged position before the final PUT`, async () => {
    const { start, state } = fixture(action);
    const monitor = await start();
    await delay(230);
    await monitor.stop();
    const written = [...state.offsets];
    assert.ok(written.length >= 2);
    state.saved = null;
    await assert.rejects(monitor.finish(0), /Reading position/);
    assert.deepEqual(state.offsets, written);
  });
}

test("a periodic write cannot cover up a lost position during the switch", async () => {
  const { start, state } = fixture();
  const monitor = await start();
  state.saved = null;
  await delay(230);
  await assert.rejects(monitor.stop(), /Reading position/);
  assert.deepEqual(state.offsets, [100001]);
});

for (const mode of ["reply-lost", "not-received"]) {
  test(`a failed PUT is not replayed and its outcome is read before writing again (${mode})`, async () => {
    const { start, state } = fixture("apply");
    const monitor = await start();
    state.mode = mode;
    await delay(230);
    await monitor.stop();
    state.mode = null;
    const attempted = state.offsets.length;
    assert.ok(attempted >= 2);
    const metrics = await monitor.finish(0);
    assert.equal(metrics.write.failures, attempted - 1);
    assert.deepEqual(state.offsets, Array.from({ length: attempted + 1 }, (_, i) => i + 1));
    assert.deepEqual(state.reads.slice(-2), [mode === "reply-lost" ? attempted : 1, attempted + 1]);
  });
}

test("an older unconfirmed offset expires after a newer acknowledgement", async () => {
  const { start, state } = fixture("apply");
  const monitor = await start();
  state.mode = "reply-lost";
  await delay(230);
  const stale = state.saved;
  state.mode = null;
  await delay(230);
  await monitor.stop();
  assert.ok(stale.scroll_offset > 1 && state.saved.scroll_offset > stale.scroll_offset);
  state.saved = stale;
  const writes = state.offsets.length;
  await assert.rejects(monitor.finish(0), /Reading position/);
  assert.equal(state.offsets.length, writes);
});

test("an unconfirmed write cannot justify a stale, foreign or never sent position", async () => {
  for (const change of [{ scroll_offset: 0 }, { scroll_offset: 50000 }, { scroll_offset: 1.5 },
    { message_id: "other" }, { conversation_id: "other" }, { block_index: 1 }]) {
    const { start, state } = fixture("apply");
    const monitor = await start();
    state.mode = "not-received";
    await delay(230);
    await monitor.stop();
    state.mode = null;
    const writes = state.offsets.length;
    state.saved = { ...state.saved, ...change };
    await assert.rejects(monitor.finish(0), /Reading position/);
    assert.equal(state.offsets.length, writes);
  }
});

test("a failed final precheck must not send a new position", async () => {
  const { start, state } = fixture();
  const monitor = await start();
  await delay(230);
  await monitor.stop();
  const writes = state.offsets.length;
  state.readStatus = 503;
  await assert.rejects(monitor.finish(0), /Cannot read|Business probes/);
  assert.equal(state.offsets.length, writes);
});

test("a temporary precheck failure neither counts as a PUT nor consumes its offset", async t => {
  const { start, state } = fixture("apply");
  const monitor = await start();
  t.after(() => monitor.stop());
  state.readStatus = 502;
  await delay(230);
  assert.deepEqual(state.offsets, [1]);
  state.readStatus = 200;
  await delay(230);
  const metrics = await monitor.finish(0);
  assert.ok(metrics.write.precheck_failures >= 1);
  assert.equal(metrics.write.failures, 0);
  assert.equal(metrics.write.samples, state.offsets.length);
  assert.equal(metrics.read.samples, metrics.write.samples + metrics.write.precheck_failures);
  assert.deepEqual(state.offsets, state.offsets.map((_, i) => i + 1));
});

test("a visible unacknowledged write cannot subsequently roll back to an earlier value", async () => {
  const { start, state } = fixture("apply");
  const monitor = await start();
  const original = state.saved;
  state.mode = "reply-lost";
  await delay(230);
  state.mode = "not-received";
  await delay(230);
  await monitor.stop();
  assert.ok(state.reads.at(-1) > original.scroll_offset);
  state.mode = null;
  state.saved = original;
  await assert.rejects(monitor.finish(0), /Reading position/);
});
