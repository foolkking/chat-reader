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

function fixture() {
  const record = { id: "fixture-id", messages: [{ id: "first", body: "private-marker" }] };
  const state = { offsets: [], stale: false, wrong: false };
  const response = body => ({ status: () => 200, json: async () => body, dispose: async () => {} });
  const request = {
    async get(path) {
      if (path.endsWith("/reading-position")) return response({ position: state.stale ? null : state.saved });
      return response({ items: [{ id: "first", current_version: {
        display_text: state.wrong ? "changed" : record.messages[0].body,
      } }] });
    },
    async put(path, options) {
      assert.ok(path.endsWith("/reading-position"));
      assert.equal(options.maxRetries, 0);
      state.offsets.push(options.data.scroll_offset);
      state.saved = { ...options.data, conversation_id: record.id };
      return response(state.saved);
    },
  };
  return { state, start: () => startContinuity(request, "https://localhost", record, "rollback") };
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
