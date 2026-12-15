import type { AdaptiveImportSession } from "./types";
import type { UploadProgress } from "./upload-transport";

// Protocol size, not a product quota. Every part is independently checked;
// the server also verifies the ordered digest root before accepting a source.
export const IMPORT_PART_BYTES = 4 * 1024 ** 2;
type UploadStatus = { offset: number } | { session: AdaptiveImportSession };
type Report = (progress: UploadProgress) => void;
const hex = (bytes: Uint8Array) => Array.from(bytes, n => n.toString(16).padStart(2, "0")).join("");

export async function uploadImportParts(files: File[], signal: AbortSignal, report: Report,
  start: (files: { name: string; size: number; root: string }[]) => Promise<UploadStatus>,
  send: (form: FormData, offset: number, digest: string, report: Report) => Promise<UploadStatus>,
): Promise<AdaptiveImportSession> {
  const total = files.reduce((n, f) => n + f.size, 0);
  const parts: { blob: Blob; offset: number; digest: string }[] = [];
  const sources = [];
  let bytes = 0;
  report({ stage: "preparing", percent: 0 });
  for (const file of files) {
    const hashes = new Uint8Array(Math.ceil(file.size / IMPORT_PART_BYTES) * 32);
    for (let pos = 0; pos < file.size; pos += IMPORT_PART_BYTES) {
      signal.throwIfAborted();
      const blob = file.slice(pos, pos + IMPORT_PART_BYTES);
      const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", await blob.arrayBuffer()));
      hashes.set(hash, pos / IMPORT_PART_BYTES * 32);
      parts.push({ blob, offset: bytes, digest: hex(hash) });
      bytes += blob.size;
      report({ stage: "preparing", percent: Math.floor(bytes * 100 / total) });
    }
    const root = hex(new Uint8Array(await crypto.subtle.digest("SHA-256", hashes)));
    sources.push({ name: file.name, size: file.size, root });
  }
  signal.throwIfAborted();
  let state = await start(sources);
  if ("session" in state) return state.session;
  for (const part of parts) {
    signal.throwIfAborted();
    const end = part.offset + part.blob.size;
    if (state.offset >= end) continue;
    if (state.offset !== part.offset) throw new Error("IMPORT_UPLOAD_RECEIPT_INVALID");
    const body = new FormData();
    body.append("chunk", part.blob, "part");
    state = await send(body, part.offset, part.digest, value => {
      const sent = part.offset + part.blob.size * (value.percent ?? 0) / 100;
      report({ stage: end === total ? value.stage : "uploading", percent: Math.floor(100 * sent / total) });
    });
    if ("session" in state) {
      if (end === total) return state.session;
      break;
    }
    if (state.offset !== end) break;
  }
  throw new Error("IMPORT_UPLOAD_RECEIPT_INVALID");
}
