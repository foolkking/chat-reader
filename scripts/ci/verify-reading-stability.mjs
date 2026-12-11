import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";

const root = process.argv[2] ?? "apps/web/test-results/reading-stability";
const gate = JSON.parse(readFileSync(join(root, "gate-evidence.json"), "utf8"));
assert.equal(gate.gate_id, "reading-stability");
assert.equal(gate.status, "passed");
assert.ok(gate.test_count >= 35, "Existing stability, seven natural-flow cases and all fold/public-output audit regressions must run.");
assert.equal(gate.result_counts.passed, gate.test_count, "Every new gate case must actually run.");
for (const status of ["skipped", "failed", "timedOut", "interrupted"]) assert.equal(gate.result_counts[status], 0);
for (const leaf of ["fast-read.json", "find-navigation.json", "find-remount.json", "early-movement.json"]) {
  const inputs = new Set([false, true]);
  for (const file of readdirSync(root, { recursive: true }).filter(name => name.endsWith(leaf))) {
    const data = JSON.parse(readFileSync(join(root, file), "utf8"));
    assert.ok(inputs.delete(data.mobile), `Unexpected or duplicate input for ${leaf}`);
    if (leaf === "fast-read.json") {
      assert.equal(data.virtual, true); assert.ok(data.lines > 12 && data.highest >= 11);
      assert.equal(data.topResets, 0); assert.equal(data.worstBacktrack, 0);
    } else if (leaf === "find-navigation.json") {
      assert.equal(data.rowsAtStart, 50); assert.equal(data.chosenNumber, 51);
      assert.equal(data.resumedNumber, 52); assert.equal(data.virtualRowRemountHighlight, true);
    } else if (leaf === "find-remount.json") {
      assert.ok(data.virtualRows > 0); assert.equal(data.targetMounted, false);
      assert.ok(data.scrollTop > 1000);
    } else {
      assert.equal(data.staleRestoreRejected, true); assert.equal(data.restoredWithoutMovement, true);
      assert.ok(data.afterUserMovement > data.initialTop + 80 && data.frames >= 15 && data.max <= 2);
      assert.equal(data.settledBeforeResponse, true);
      assert.ok(data.inputSettlement?.quietFrames >= 4);
      assert.equal(data.inputSettlement.top, data.afterUserMovement);
      assert.ok(data.mobile ? data.inputSettlement.touchMoves > 0 : data.inputSettlement.wheels > 0);
      assert.ok(Math.abs(data.afterLateRestore - data.afterUserMovement) <= 1);
      assert.ok(Array.isArray(data.programmaticScroll), "Retain the actual programmatic scroll calls for diagnosis");
    }
  }
  assert.equal(inputs.size, 0, `Missing real browser evidence: ${leaf}`);
}
const passages = readdirSync(root, { recursive: true }).filter(name => name.endsWith("media-passage.json"));
const delayedPassages = readdirSync(root, { recursive: true }).filter(name => name.endsWith("late-detail-edge-trace.json"));
const delayedInputs = new Set([false, true]);
const requiredPassages = new Set(["text","image","long-image","math","mixed","turns"].flatMap(kind => [false,true].map(mobile=>`${kind}/${mobile}`)));
for (const name of [...passages, ...delayedPassages]) {
  const {kind,mobile,images,phases} = JSON.parse(readFileSync(join(root,name),"utf8"));
  if (name.endsWith("late-detail-edge-trace.json")) {
    assert.equal(kind, "turns");
    assert.ok(delayedInputs.delete(mobile), "Unexpected or duplicate delayed-detail input");
    const arrivals = JSON.parse(readFileSync(join(root, dirname(name), "detail-turn-arrival-order.json"), "utf8"));
    const detailIndex = arrivals.indexOf("detail");
    assert.ok(detailIndex >= 3, "Detail must arrive after the initial turn window");
    assert.ok(arrivals.slice(0, detailIndex).filter(kind => kind === "turn").length >= 3);
  } else {
    assert.ok(requiredPassages.delete(`${kind}/${mobile}`), "Unexpected or duplicate gesture trace");
  }
  assert.deepEqual(phases.map(p=>p.direction),[-1,1,-1,1]);
  if (["image","long-image","mixed"].includes(kind)) assert.ok(images>0 && phases.some(p=>p.image));
  if (["math","mixed","turns"].includes(kind)) assert.ok(phases.some(p=>p.math));
  if (kind==="turns") assert.ok(phases.some(p=>p.edge) && phases.some(p=>p.newArticles>0));
  for (const p of phases) {
    assert.ok(p.comparisons>8 && p.blank===0 && p.unmeasuredGap<=.5 && p.worst<=2 && p.reverse<=4);
    assert.ok(p.invisibleTextFrames === 0 && p.textWorst <= 2 && p.frames.length > 8);
    assert.ok(p.frames.every(f => Number.isFinite(f.time) && Number.isFinite(f.scroll) && typeof f.writer === "string"));
    assert.ok(p.travelled>(mobile?130:320), "Zero reversal is not success if the text did not move");
  }
  assert.ok(phases.reduce((total, p) => total + p.textFrames, 0) > 8, "Real character witnesses, not just scrollTop, must be measured");
}
assert.equal(requiredPassages.size,0,"All twelve input/content combinations must produce frame measurements");
assert.equal(delayedInputs.size,0,"Both delayed-detail inputs must produce separate verified frame measurements");
const files = readdirSync(root, { recursive: true }).filter(name => /(?:stopped|down|up|viewer)-frames\.json$/.test(name));
assert.equal(files.length, 16 * 4, "All four surfaces, two widths, normal/virtual, stationary, both scroll directions and Viewer round-trips need frame evidence.");
for (const phase of ["stopped", "down", "up", "viewer"])
  assert.equal(files.filter(file => file.endsWith(`${phase}-frames.json`)).length, 16);
for (const file of files) {
  const evidence = JSON.parse(readFileSync(join(root, file), "utf8"));
  assert.ok(evidence.frames.length > 10);
  assert.ok(evidence.frames.every(frame => [frame.top, frame.time, frame.scroll, frame.height].every(Number.isFinite)));
  assert.ok(Array.isArray(evidence.corrections));
  assert.ok(Array.isArray(evidence.events));
  if (file.endsWith("viewer-frames.json")) {
    assert.ok(evidence.events.some(event => event.type === "pointerdown" && event.targetsAnchor), "Viewer needs a real hit-tested trigger action.");
    assert.ok(evidence.frames.some(frame => frame.viewerLocked && frame.viewerVisible));
    assert.equal(evidence.frames.at(-1).viewerLocked, false, "Viewer must relinquish reading ownership.");
  }
  if (file.endsWith("stopped-frames.json") || file.endsWith("viewer-frames.json")) {
    const first = evidence.frames[0].top;
    assert.ok(Math.max(...evidence.frames.map(frame => Math.abs(frame.top - first))) <= 2);
    assert.ok(Math.abs(evidence.frames.at(-1).top - first) <= 1);
  }
}
const foldFiles = readdirSync(root, { recursive: true }).filter(name => /fold-(?:preserved|hidden|cancelled)-frames\.json$/.test(name));
assert.equal(foldFiles.length, 12, "Each of four surfaces needs all three collapse branches in addition to the original 64 traces.");
for (const phase of ["preserved", "hidden", "cancelled"])
  assert.equal(foldFiles.filter(file => file.endsWith(`fold-${phase}-frames.json`)).length, 4);
for (const file of foldFiles) {
  const evidence = JSON.parse(readFileSync(join(root, file), "utf8")), frames = evidence.frames;
  assert.ok(frames.length > 10);
  assert.ok(frames.every(frame => [frame.top, frame.time, frame.scroll, frame.height].every(Number.isFinite)));
  for (const frame of frames) assert.deepEqual(frame.otherScroll, frames[0].otherScroll, "Other Compare scroller must remain stationary.");
  if (file.endsWith("preserved-frames.json")) {
    assert.ok(evidence.events.some(event => event.type === "keydown"));
    assert.ok(Math.max(...frames.map(frame => Math.abs(frame.top - frames[0].top))) <= 2);
    assert.ok(Math.abs(frames.at(-1).top - frames[0].top) <= 1);
  } else if (file.endsWith("hidden-frames.json")) {
    assert.ok(evidence.events.some(event => event.type === "pointerdown" && event.targetsAnchor));
    const aligned = frames.findIndex(frame => Math.abs(frame.top - 120) <= 1);
    assert.ok(aligned >= 0);
    assert.ok(frames.slice(aligned).every(frame => Math.abs(frame.top - 120) <= 2));
    assert.ok(Math.abs(frames.at(-1).top - 120) <= 1);
  } else {
    assert.equal(evidence.preDefaultWheel, true, "Movement needs a pre-default wheel baseline, not post-compositor delivery.");
    const wheel = evidence.events.find(event => event.type === "wheel");
    assert.ok(wheel);
    assert.equal(wheel.cancelable, true);
    assert.equal(wheel.trusted, true, "The probe must observe a real wheel, not dispatchEvent.");
    const after = frames.filter(frame => frame.time >= wheel.time);
    assert.ok(after.length > 10);
    for (let i = 1; i < after.length; i++) assert.ok(after[i].top - after[i - 1].top <= 2);
    assert.ok(after.at(-1).top < wheel.top - 20);
  }
}
const passiveFiles = readdirSync(root, { recursive: true }).filter(name => name.endsWith("fold-passive-frames.json"));
assert.equal(passiveFiles.length, 4, "Pre-default measurement must not replace the normal passive delivery path.");
for (const file of passiveFiles) {
  const evidence = JSON.parse(readFileSync(join(root, file), "utf8"));
  assert.equal(evidence.preDefaultWheel, false);
  const wheel = evidence.events.find(event => event.type === "wheel");
  assert.equal(wheel?.trusted, true);
  const frames = evidence.frames.filter(frame => frame.time >= wheel.time);
  assert.ok(frames.length > 10);
  assert.ok(frames.every(frame => [frame.top, frame.time, frame.scroll, frame.height].every(Number.isFinite)));
  for (const frame of frames) assert.ok(frame.top - wheel.top <= 2);
  for (let i = 1; i < frames.length; i++) assert.ok(frames[i].top - frames[i - 1].top <= 2);
  assert.ok(frames.at(-1).top - wheel.top <= 1);
  for (const frame of evidence.frames) assert.deepEqual(frame.otherScroll, evidence.frames[0].otherScroll);
}
const coldShell = readdirSync(root, { recursive: true }).filter(name => name.endsWith("viewer-cold-shell.json"));
assert.equal(coldShell.length, 1);
const shellFrames = JSON.parse(readFileSync(join(root, coldShell[0]), "utf8")).frames;
assert.ok(shellFrames.length > 30);
for (const frame of shellFrames) for (let axis = 0; axis < 4; axis++) {
  assert.ok(Number.isFinite(frame[axis]));
  assert.ok(Math.abs(frame[axis] - shellFrames[0][axis]) <= 1);
}
console.info("reading-stability: required cases, original 64 traces, 12 collapse plus 4 passive traces and cold Viewer shell verified");
