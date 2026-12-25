import { Zip, ZipDeflate, ZipPassThrough } from "fflate";
import { Sha256Accumulator } from "./offline-sha256";

const encoder = new TextEncoder();
const ZIP32_LIMIT = 0xffffffff;
const MAX_LOCAL_BUNDLE_BYTES = 256 * 1024 * 1024;
const MAX_OFFLINE_ANNOTATION_DOCUMENT_BYTES = 16 * 1024 * 1024;

// Release-line limits apply to the encoded source, before compression. A highly
// compressible document must not bypass them just because its ZIP is small.
export function assertOfflineExportSize(totalBytes: number, annotationDocumentBytes = 0) {
  if (annotationDocumentBytes > MAX_OFFLINE_ANNOTATION_DOCUMENT_BYTES) {
    throw new Error("The offline annotation document exceeds 16 MiB. Export it while online instead.");
  }
  if (totalBytes > MAX_LOCAL_BUNDLE_BYTES) {
    throw new Error("Offline export exceeds the 256 MiB browser safety limit. Export while online instead.");
  }
}

/** fflate produces bytes synchronously. Wait for the browser's Blob consumer
 * after each input chunk instead of collecting the entire archive in JS. */
export class OfflineBlobStream {
  private readonly writer: WritableStreamDefaultWriter<Uint8Array>;
  private readonly blob: Promise<Blob>;
  private failure?: Error;
  private bytes = 0;

  constructor(contentType: string, private readonly check: () => void) {
    const stream = new TransformStream<Uint8Array, Uint8Array>(undefined, new ByteLengthQueuingStrategy({ highWaterMark: 1024 * 1024 }));
    this.writer = stream.writable.getWriter();
    this.blob = new Response(stream.readable, { headers: { "Content-Type": contentType } }).blob();
    void this.blob.catch(error => this.fail(error));
  }

  push(chunk: Uint8Array) {
    this.check();
    if (this.failure) throw this.failure;
    if (!chunk.byteLength) return;
    this.bytes += chunk.byteLength;
    void this.writer.write(chunk).catch(error => this.fail(error));
  }

  async waitForCapacity() {
    if (this.failure) throw this.failure;
    await this.writer.ready;
  }

  async finish() {
    if (this.failure) throw this.failure;
    await this.writer.close();
    const blob = await this.blob;
    this.check();
    if (blob.size !== this.bytes) throw new Error("Incomplete offline export.");
    return blob;
  }

  fail(error: unknown) {
    if (this.failure) return;
    this.failure = error instanceof Error ? error : new Error(String(error));
    void this.writer.abort(this.failure).catch(() => undefined);
  }
}

export type ByteSink = Pick<OfflineBlobStream, "push" | "waitForCapacity">;

export async function pushText(sink: ByteSink, text: string) {
  for (let offset = 0; offset < text.length;) {
    let end = Math.min(text.length, offset + 64 * 1024);
    if (end < text.length && text.charCodeAt(end - 1) >= 0xd800 && text.charCodeAt(end - 1) <= 0xdbff) end--;
    sink.push(encoder.encode(text.slice(offset, end)));
    await sink.waitForCapacity();
    offset = end;
  }
}

export class OfflineZipWriter {
  private readonly output: OfflineBlobStream;
  private readonly zip: Zip;
  private readonly names = new Set<string>();
  private written = 0;
  private sourceBytes = 0;

  constructor(check: () => void) {
    this.output = new OfflineBlobStream("application/zip", check);
    this.zip = new Zip((error, chunk) => {
      if (error) throw error;
      this.written += chunk.byteLength;
      // fflate's writer emits ZIP32 fields. Never deliver a wrapped offset.
      if (this.written >= ZIP32_LIMIT) throw new Error("Offline export exceeds ZIP32 capacity.");
      this.output.push(chunk);
    });
  }

  async add(name: string, produce: (sink: ByteSink) => Promise<void>, store = false) {
    if (this.names.has(name)) throw new Error("Duplicate offline export member.");
    if (this.names.size >= 0xfffe) throw new Error("Offline export exceeds ZIP32 entry count.");
    this.names.add(name);
    const entry = store ? new ZipPassThrough(name) : new ZipDeflate(name, { level: 6 });
    this.zip.add(entry);
    const hash = new Sha256Accumulator();
    await produce({
      push: chunk => {
        this.sourceBytes += chunk.byteLength;
        assertOfflineExportSize(this.sourceBytes, name === "annotations.md" ? entry.size + chunk.byteLength : 0);
        hash.update(chunk);
        entry.push(chunk, false);
      },
      waitForCapacity: () => this.output.waitForCapacity(),
    });
    entry.push(new Uint8Array(), true);
    await this.output.waitForCapacity();
    return { sha256: hash.digestHex(), byte_size: entry.size };
  }

  text(name: string, text: string, store = false) {
    return this.add(name, sink => pushText(sink, text), store);
  }

  finish() {
    this.zip.end();
    return this.output.finish();
  }

  fail(error: unknown) {
    this.output.fail(error);
    this.zip.terminate();
  }
}
