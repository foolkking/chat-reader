import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../../apps/web/features/conversations/", import.meta.url));
const source = readFileSync(`${root}conversation-deletion-provider.tsx`, "utf8");

test("deletion admission delegates every non-empty deduplicated selection to the server quota", () => {
  const submit = source.slice(source.indexOf("const submit:"));
  assert.match(submit, /const orderedIds = \[\.\.\.new Set\(ids\)\];\s*if \(!orderedIds\.length\) return;/s);
  assert.doesNotMatch(submit, /orderedIds\.length\s*>\s*5000/);
});

test("a deletion admission rejection still publishes the existing recovery state", () => {
  const send = source.slice(source.indexOf("const send ="));
  assert.match(send, /request\.reason = deletionFailure\(error\);[\s\S]*publish\(request, request\.reason === "unknown" \? "unknown" : "rejected"\);/);
});
