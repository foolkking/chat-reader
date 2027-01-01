// Exercise the same synthetic conversation throughout a program switch. Keep
// identifiers, reply text and browser credentials out of the metrics artifact.
const assert = require("node:assert/strict");
const { setTimeout: delay } = require("node:timers/promises");

function summarize(samples, start) {
  assert.ok(samples.length >= 3 && samples[0].ok && samples.at(-1).ok,
    "Business probes must bracket the switch with successful requests");
  let last = samples[0], gaps = 0, failures = 0, longest = 0, widest = 0;
  let failed = false, before = null, after = null, maxLatency = 0;
  for (const sample of samples) {
    assert.ok(sample.end >= sample.begin && (sample === last || sample.begin >= last.end));
    maxLatency = Math.max(maxLatency, sample.end - sample.begin);
    if (!sample.ok) {
      failures++;
      failed = true;
      continue;
    }
    widest = Math.max(widest, sample.end - last.end);
    if (failed) {
      // Conservative bracket, including both successful requests. We cannot
      // know precisely when within that window the service stopped or resumed.
      const bound = sample.end - last.begin;
      if (bound > longest || gaps === 0) {
        longest = bound;
        before = Math.round(last.end - start);
        after = Math.round(sample.end - start);
      }
      gaps++;
      failed = false;
    }
    last = sample;
  }
  return {
    samples: samples.length, failures, gaps,
    max_latency_ms: Math.ceil(maxLatency),
    max_success_interval_ms: Math.ceil(widest),
    longest_interruption_upper_ms: Math.ceil(longest),
    last_good_ms: before, first_recovered_ms: after,
  };
}

async function probe(send, verify) {
  const begin = performance.now();
  let response;
  try {
    response = await send();
  } catch (error) {
    // Only transport interruptions qualify. A broken assertion, invalid
    // request, denied session or incorrect body must fail the rehearsal.
    if (!/\b(?:ECONNRESET|ECONNREFUSED|EPIPE|socket hang up|Timeout \d+ms exceeded)\b/i.test(error.message)) {
      throw error;
    }
    return { begin, end: performance.now(), ok: false };
  }
  try {
    const status = response.status();
    const ok = status === 200;
    if (ok) verify(await response.json());
    else assert.ok([502, 503, 504].includes(status), `Unexpected business response ${status}`);
    return { begin, end: performance.now(), ok };
  } finally {
    await response.dispose();
  }
}

async function startContinuity(request, origin, record, action) {
  const path = `${origin}/api/conversations/${record.id}`;
  const read = [], write = [];
  // The sole writer sends consecutive offsets. A lost reply can mean either
  // that the PUT committed or that the server never received it.
  let offset = action === "apply" ? 0 : 100000;
  let confirmed = null, precheckFailures = 0;
  const options = { timeout: 1800, maxRedirects: 0, maxRetries: 0 };
  const verifyPosition = (value, earliest) => {
    assert.ok(value?.conversation_id === record.id && value.message_id === record.messages[0].id &&
      value.block_index === 0 && Number.isSafeInteger(value.scroll_offset) &&
      value.scroll_offset >= earliest && value.scroll_offset <= offset,
    "Reading position did not survive the program switch");
    // A read can confirm an ambiguous PUT. Never accept an older value again.
    confirmed = value.scroll_offset;
  };
  const readBack = () => probe(() => request.get(path + "/reading-position", options),
    body => verifyPosition(body.position, confirmed));
  const writePosition = async () => {
    // Check before every overwrite, including the first periodic write after
    // service resumes. An unavailable check is not a failed PUT or a retry.
    if (confirmed !== null && !(await readBack()).ok) {
      precheckFailures++;
      return null;
    }
    offset++;
    return probe(() => request.put(path + "/reading-position", {
      ...options, headers: { Origin: origin },
      data: { message_id: record.messages[0].id, block_index: 0, scroll_offset: offset },
    }), value => verifyPosition(value, offset));
  };
  const sample = async () => {
    const [r, w] = await Promise.all([
      probe(() => request.get(path + "/reader-turn", options), body => {
        assert.ok(body.items?.length === record.messages.length && record.messages.every((m, i) =>
          body.items[i].id === m.id && body.items[i].current_version.display_text === m.body),
        "Reader message order, identity or text changed during the program switch");
      }),
      writePosition(),
    ]);
    read.push(r);
    if (w) write.push(w);
    return r.ok && w?.ok;
  };
  assert.ok(await sample(), "Business probes failed before the program switch");
  const controller = new AbortController();
  let failure;
  const running = (async () => {
    while (!controller.signal.aborted) {
      await delay(200, undefined, { signal: controller.signal });
      await sample();
    }
  })().catch(error => {
    if (!(controller.signal.aborted && error.name === "AbortError")) failure = error;
  });
  const stop = async () => {
    controller.abort();
    await running;
    if (failure) throw failure;
  };
  return {
    stop,
    async finish(start) {
      await stop();
      assert.ok(await sample(), "Business probes failed after the program switch");
      const saved = await readBack();
      assert.ok(saved.ok, "Cannot read back the last acknowledged position");
      return { read: summarize(read, start),
        write: { ...summarize(write, start), precheck_failures: precheckFailures } };
    },
  };
}

module.exports = { probe, summarize, startContinuity };
