import assert from "node:assert/strict";
import { test } from "node:test";
import { loadOfflineAccess, loadWebApi } from "./web-api-fixture.mjs";

function fixture(status = "ready") {
  const calls = [], sessions = [], failures = [];
  const window = new EventTarget();
  const access = loadOfflineAccess(window);
  window.addEventListener(access.AUTH_UNAUTHORIZED_EVENT, event => {
    failures.push([access.authenticationGeneration(), event.detail.reason]);
  });
  access.configureOfflineAccess(false);
  const api = loadWebApi({
    "./offline-access": access,
    "./server-session": {
      serverSession: () => ({ status, userId: "synthetic" }),
      observeSessionResponse: (response, owner) => sessions.push([response.status, owner]),
    },
    "./archive-task-state": {}, "./request-deadline": {}, "./upload-transport": {}, "./import-parts": {},
  }, async (path, init) => {
    calls.push({ path, ...init });
    if (path.endsWith("/expired")) access.configureOfflineAccess(true);
    if (path === "/api/imports/preview") {
      return Response.json({ detail: { code: "pairing_ambiguous", message: "Synthetic diagnostics" } }, { status: 422 });
    }
    if (path.endsWith("/expired") || path.endsWith("/denied") || path.endsWith("/unlock")) {
      return Response.json({ detail: { code: "DENIED", message: "denied" } }, {
        status: 401, headers: { "X-Chat-Reader-Auth-Reason": "expired" },
      });
    }
    return init.method === "DELETE" ? new Response(null, { status: 204 }) : Response.json({ ok: true });
  }, window);
  return { api, calls, sessions, failures };
}

test("the original preview entry localizes structured errors through the shared transport", async () => {
  const { api, calls, sessions, failures } = fixture();
  await assert.rejects(api.previewImport([new File(["{}"], "对话.json"), new File(["## User"], "对话.md")]),
    error => error instanceof api.ApiRequestError && error.status === 422 && error.code === "pairing_ambiguous"
      && error.message === "JSON 与 Markdown 存在多个同等可靠的配对结果，无法确定消息对应关系。");
  assert.equal(calls.length, 1);
  assert.equal(calls[0].method, "POST");
  assert.deepEqual(calls[0].body.getAll("files").map(file => file.name), ["对话.json", "对话.md"]);
  assert.deepEqual(sessions, [[422, "synthetic"]]);
  assert.deepEqual(failures, []);
});

test("the public Reader keeps escaped tokens, turn anchors and cancellable JSON search", async () => {
  const { api, calls, failures } = fixture("sign-in-required");
  const controller = new AbortController();
  await api.getSharedReaderTurn("a/中", "m +");
  await api.findSharedConversation("a/中", { query: "表", offset: 3, signal: controller.signal });
  await assert.rejects(api.unlockSharedConversation("a/中", "synthetic"), error =>
    error instanceof api.ApiRequestError && error.status === 401 && error.code === "DENIED");
  assert.deepEqual(calls.map(c => c.path), [
    "/api/shared/a%2F%E4%B8%AD/reader-turn?anchor_message_id=m+%2B",
    "/api/shared/a%2F%E4%B8%AD/find", "/api/shared/a%2F%E4%B8%AD/unlock",
  ]);
  assert.equal(calls[1].signal, controller.signal);
  assert.equal(calls[1].method, "POST");
  assert.deepEqual(JSON.parse(calls[1].body), { q: "表", document_type: "message", limit: 50, offset: 3, match_offset: 0 });
  assert.ok(calls.every(c => c.cache === "no-store"));
  assert.deepEqual(failures, []);
  await assert.rejects(api.getSkill("synthetic"), error => error instanceof api.ApiRequestError && error.status === 401);
  assert.equal(calls.length, 3);
});

test("Skill cancellation, multipart upload, 204 and late authentication failures use the original API", async () => {
  const { api, calls, sessions, failures } = fixture();
  const controller = new AbortController();
  await api.getSkills({ category: "example", locale: "zh-CN" }, controller.signal);
  controller.abort();
  assert.equal(calls[0].signal.aborted, true);
  assert.equal(calls[0].path, "/api/skills?category=example&locale=zh-CN");
  const file = new File(["# example"], "示例.md");
  await api.replaceSkillBundle("one", 2, file, true);
  assert.equal(calls[1].path, "/api/admin/system-skills/one/revisions");
  assert.equal(calls[1].body.get("base_revision"), "2");
  assert.equal(calls[1].body.get("file").name, file.name);
  assert.equal(await calls[1].body.get("file").text(), "# example");
  assert.equal(calls[1].headers["Content-Type"], undefined);
  assert.equal(await api.deleteSkill("one"), undefined);
  assert.equal(calls[2].method, "DELETE");
  for (const key of ["denied", "expired"]) {
    await assert.rejects(api.getSkill(key), error =>
      error instanceof api.ApiRequestError && error.status === 401 && error.path === `/api/skills/${key}`);
  }
  assert.deepEqual(failures, [[1, "expired"]]);
  assert.deepEqual(sessions, [200, 200, 204, 401].map(code => [code, "synthetic"]));
});
