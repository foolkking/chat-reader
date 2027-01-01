import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const require = createRequire(new URL("../../apps/web/package.json", import.meta.url));
const ts = require("typescript");
const units = new Set(["./api", "./api-request", "./api-shared-reader", "./api-skills"]);
const compiled = new Map();

function compile(name) {
  if (!compiled.has(name)) {
    const path = new URL(`../../apps/web/lib/${name}.ts`, import.meta.url);
    const { outputText } = ts.transpileModule(readFileSync(path, "utf8"), {
      compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
    });
    compiled.set(name, new Function("require", "exports", "fetch", "window", outputText));
  }
  return compiled.get(name);
}

// Only dependencies outside the API client are fixtures. Each test gets its
// own module graph so that two clients share one real error class and transport.
export function loadOfflineAccess(window) {
  const access = {};
  compile("./offline-access")(assert.fail, access, undefined, window);
  return access;
}

export function loadWebApi(dependencies, fetch, window) {
  const loaded = new Map();
  const loading = new Set();
  function load(name) {
    if (Object.hasOwn(dependencies, name)) return dependencies[name];
    assert.ok(units.has(name), `Unexpected API dependency ${name}`);
    assert.ok(!loading.has(name), `API dependency cycle at ${name}`);
    if (!loaded.has(name)) {
      loading.add(name);
      const exports = {};
      compile(name)(load, exports, fetch, window);
      loaded.set(name, exports);
      loading.delete(name);
    }
    return loaded.get(name);
  }
  return load("./api");
}
