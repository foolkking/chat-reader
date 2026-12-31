import { Inflate, ZipPassThrough } from "fflate";
import { ASSET_SLICE_BYTES, assetWorkBudget, createAssetDigest } from "./offline-asset-stream";

export type OfflinePackageImportErrorCode = "DOWNLOAD" | "QUOTA" | "CAPACITY" | "MALFORMED" | "STORAGE_WRITE" | "OFFLINE_BASE_CHANGED" | "OFFLINE_SOURCE_CHANGED";

export type OfflineSpaceEstimate = { stage: "transfer" | "write"; required: number; available: number };

export class OfflinePackageImportError extends Error {
  constructor(
    public readonly code: OfflinePackageImportErrorCode,
    message: string,
    options?: ErrorOptions,
    readonly space?: OfflineSpaceEstimate,
  ) {
    super(message, options);
    this.name = "OfflinePackageImportError";
  }
}

type Entry = { name: string; offset: number; compressed: number; size: number; method: number; crc: number };

function malformed(): never {
  throw new OfflinePackageImportError("MALFORMED", "Offline package archive could not be read.");
}

function uint64(view: DataView, at: number): number {
  const value = Number(view.getBigUint64(at, true));
  if (!Number.isSafeInteger(value)) malformed();
  return value;
}

// ZIP64 stores only the fields that overflowed, in the order specified by APPNOTE.
function readZip64(entry: Entry, extra: DataView) {
  for (let i = 0; i + 4 <= extra.byteLength;) {
    const kind = extra.getUint16(i, true), end = i + 4 + extra.getUint16(i + 2, true);
    if (end > extra.byteLength) malformed();
    if (kind === 1) {
      let pos = i + 4;
      for (const key of ["size", "compressed", "offset"] as const) {
        if (entry[key] !== 0xffffffff) continue;
        if (pos + 8 > end) malformed();
        entry[key] = uint64(extra, pos);
        pos += 8;
      }
      return;
    }
    i = end;
  }
  malformed();
}

/** Inspect the central directory before inflating anything. A local-header-only
 * unzipper misses truncated directories, forged budgets and data descriptors.
 * Keep the compressed data in a browser-managed Blob and only page the headers. */
export async function openOfflineArchive(blob: Blob, entryLimit: number, expandedLimit: number, check: () => void, signal?: AbortSignal) {
  let base = 0, page = new ArrayBuffer(0);
  async function view(at: number, size: number) {
    check();
    if (at < 0 || size > blob.size - at) malformed();
    if (at < base || at + size > base + page.byteLength) {
      base = at;
      page = await blob.slice(at, at + Math.max(64 * 1024, size)).arrayBuffer();
    }
    return new DataView(page, at - base, size);
  }
  const tailSize = Math.min(blob.size, 22 + 0xffff);
  const tail = await view(blob.size - tailSize, tailSize);
  let end = tailSize - 22;
  while (end >= 0 && (tail.getUint32(end, true) !== 0x06054b50 || end + 22 + tail.getUint16(end + 20, true) !== tailSize)) end--;
  if (end < 0 || tail.getUint32(end + 4, true) !== 0) malformed();
  let count = tail.getUint16(end + 10, true), length = tail.getUint32(end + 12, true), start = tail.getUint32(end + 16, true);
  let directoryEnd = blob.size - tailSize + end;
  if (count === 0xffff || start === 0xffffffff || length === 0xffffffff) {
    const locator = await view(directoryEnd - 20, 20);
    if (locator.getUint32(0, true) !== 0x07064b50 || locator.getUint32(16, true) !== 1) malformed();
    directoryEnd = uint64(locator, 8);
    const footer = await view(directoryEnd, 56);
    if (footer.getUint32(0, true) !== 0x06064b50 || footer.getUint32(16, true) !== 0) malformed();
    count = uint64(footer, 32);
    length = uint64(footer, 40);
    start = uint64(footer, 48);
  }
  if (length !== directoryEnd - start || count > length / 46) malformed();
  const entries = new Map<string, Entry>();
  const decoder = new TextDecoder("utf-8", { fatal: true });
  let cursor = start, expanded = 0;
  for (let i = 0; i < count; i++) {
    const header = await view(cursor, 46);
    if (header.getUint32(0, true) !== 0x02014b50 || (header.getUint16(8, true) & 1)) malformed();
    const names = header.getUint16(28, true), extras = header.getUint16(30, true);
    const name = decoder.decode(await view(cursor + 46, names));
    if (!name || name.includes("\\") || name.includes("\0") || name.split("/").some(part => !part || part === "." || part === "..") || entries.has(name)) malformed();
    const entry: Entry = { name, method: header.getUint16(10, true), crc: header.getUint32(16, true),
      compressed: header.getUint32(20, true), size: header.getUint32(24, true), offset: header.getUint32(42, true) };
    if (entry.size === 0xffffffff || entry.compressed === 0xffffffff || entry.offset === 0xffffffff) {
      readZip64(entry, await view(cursor + 46 + names, extras));
    }
    if (entry.size > entryLimit || entry.size > expandedLimit - expanded) {
      throw new OfflinePackageImportError("CAPACITY", "Offline package expands beyond the safe browser import limit.");
    }
    if ((entry.method !== 0 && entry.method !== 8) || entry.compressed > start - entry.offset - 30) malformed();
    expanded += entry.size;
    entries.set(name, entry);
    cursor += 46 + names + extras + header.getUint16(32, true);
  }
  if (cursor !== directoryEnd) malformed();

  async function body(entry: Entry, sha256?: string) {
    const header = await view(entry.offset, 30);
    if (header.getUint32(0, true) !== 0x04034b50 || header.getUint16(8, true) !== entry.method || (header.getUint16(6, true) & 1)) malformed();
    const names = header.getUint16(26, true);
    const at = entry.offset + 30 + names + header.getUint16(28, true);
    if (entry.compressed > start - at || decoder.decode(await view(entry.offset + 30, names)) !== entry.name) malformed();
    const hash = sha256 ? await createAssetDigest(entry.size, signal) : null;
    check();
    const input = blob.slice(at, at + entry.compressed).stream();
    const crc = new ZipPassThrough(entry.name);
    crc.ondata = () => undefined;
    const yieldIfBusy = assetWorkBudget(check);
    const expandedBody = entry.method === 8 ? inflateRaw(input) : input;
    return expandedBody.pipeThrough(new TransformStream<Uint8Array, Uint8Array>({
      async transform(chunk, controller) {
        check();
        if (chunk.byteLength > entry.size - crc.size) malformed();
        for (let offset = 0; offset < chunk.length; offset += ASSET_SLICE_BYTES) {
          const slice = chunk.subarray(offset, offset + ASSET_SLICE_BYTES);
          crc.push(slice, false);
          hash?.update(slice);
          await yieldIfBusy();
        }
        controller.enqueue(chunk);
      },
      flush() {
        check();
        crc.push(new Uint8Array(), true);
        if (crc.size !== entry.size || (crc.crc >>> 0) !== entry.crc || (hash && hash.digestHex() !== sha256?.toLowerCase())) malformed();
      },
    }));
  }
  return { entries, expanded, body };
}

function inflateRaw(input: ReturnType<Blob["stream"]>) {
  // Native inflate can expand an entire multi-MiB Blob chunk before observing
  // downstream backpressure. Feed both decoders one small slice per pull.
  const reader = input.getReader();
  let rest = new Uint8Array();
  const source = new ReadableStream<Uint8Array<ArrayBuffer>>({
    async pull(controller) {
      if (!rest.length) {
        const { done, value } = await reader.read();
        if (done) {
          reader.releaseLock();
          controller.close();
          return;
        }
        rest = value;
      }
      controller.enqueue(rest.subarray(0, 4096));
      rest = rest.subarray(4096);
    },
    cancel: reason => reader.cancel(reason),
  });
  try {
    return source.pipeThrough(new DecompressionStream("deflate-raw"));
  } catch {
    // Older browsers support deflate but not raw ZIP deflate.
    let inflate: Inflate;
    return source.pipeThrough(new TransformStream<Uint8Array, Uint8Array>({
      start(controller) { inflate = new Inflate(chunk => { if (chunk.length) controller.enqueue(chunk); }); },
      transform(chunk) { inflate.push(chunk, false); },
      flush() { inflate.push(new Uint8Array(), true); },
    }));
  }
}
