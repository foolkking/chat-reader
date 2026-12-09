// Same-origin worker. Treat all template members strictly as bytes; do not
// import package code, use an external worker URL, or request any network data.
import { strFromU8, strToU8, unzipSync, zipSync } from "fflate";

type Build = { archive: ArrayBuffer; version: string; origin: string; sha256: string };
const neutral = "https://reader.example.test";
const source = "https://chatgpt.com/*", images = "https://images.openai.com";
const policy = (origin: string) => "script-src 'self'; object-src 'none'; base-uri 'none'; connect-src 'self' " + origin + " " + images;
const config = (origin: string) => "globalThis.READER_ORIGIN=" + JSON.stringify(origin) + ";\n";
const digest = async (bytes: ArrayBuffer) => Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)),
  x => x.toString(16).padStart(2, "0")).join("");

async function bind({ archive, version, origin, sha256 }: Build) {
  const url = new URL(origin);
  const hostname = url.hostname.replace(/\.$/, "");
  if (origin !== self.location.origin || origin !== url.origin || origin === neutral ||
      [new URL(neutral).hostname, "chatgpt.com", "chat.openai.com", "images.openai.com"].includes(hostname) ||
      !(url.protocol === "https:" || url.protocol === "http:" && ["localhost", "127.0.0.1"].includes(url.hostname)) ||
      !archive.byteLength || archive.byteLength > 4 * 1024 ** 2 || await digest(archive) !== sha256) throw Error();
  const seen = new Set<string>();
  let total = 0;
  const files = unzipSync(new Uint8Array(archive), { filter(entry) {
    const name = entry.name.toLowerCase();
    if (seen.size >= 128 || seen.has(name) || name.length > 192 ||
        !name.split("/").every(part => /^[a-z0-9][a-z0-9_.-]*$/.test(part)) ||
        (total += entry.originalSize) > 16 * 1024 ** 2) throw Error();
    seen.add(name);
    return true;
  } });
  const raw = strFromU8(files["manifest.json"]), m = JSON.parse(raw);
  const key = Uint8Array.from(atob(m.key), c => c.charCodeAt(0));
  const id = (await digest(key.buffer)).slice(0, 32).replace(/./g, c => String.fromCharCode(97 + parseInt(c, 16)));
  if (id !== "gihbiofiiflkckcmomddkkjkoifkddfi" || raw !== JSON.stringify(m, null, 2) ||
      m.version !== version || m.manifest_version !== 3 || strFromU8(files["config.js"]) !== config(neutral) ||
      JSON.stringify(m.host_permissions) !== JSON.stringify([neutral + "/*", source, images + "/*"]) ||
      m.content_security_policy?.extension_pages !== policy(neutral)) throw Error();
  // Keep packager order, compressor options and local-time DOS date for a ZIP
  // independently verifiable by verify-reader-distribution.cjs on any OS.
  m.host_permissions[0] = origin + "/*";
  m.content_security_policy.extension_pages = policy(origin);
  files["manifest.json"] = strToU8(JSON.stringify(m, null, 2));
  files["config.js"] = strToU8(config(origin));
  const result = zipSync(files, { level: 6, mtime: new Date(2000, 0, 1) });
  const bytes = Uint8Array.from(result).buffer;
  return { bytes, sha256: await digest(bytes) };
}

self.onmessage = async (e: MessageEvent<Build>) => {
  try {
    const data = await bind(e.data);
    (self as unknown as {postMessage: (result: typeof data, transfer: Transferable[]) => void})
      .postMessage(data, [data.bytes]);
  } catch {
    self.postMessage({ failed: true });
  }
};
