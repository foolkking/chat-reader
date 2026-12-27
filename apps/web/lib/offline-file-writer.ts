import { ZipDeflate, ZipPassThrough } from "fflate";
import { pushText, type ByteSink } from "./offline-export-stream";
import { Sha256Accumulator } from "./offline-sha256";

const encoder = new TextEncoder();
const max32 = 0xffffffff;
const batchBytes = 512 * 1024;

function record(size: number, signature: number) {
  const bytes = new Uint8Array(size);
  const view = new DataView(bytes.buffer);
  view.setUint32(0, signature, true);
  return {
    bytes,
    u16: (offset: number, value: number) => view.setUint16(offset, value, true),
    u32: (offset: number, value: number) => view.setUint32(offset, value, true),
    u64: (offset: number, value: number) => view.setBigUint64(offset, BigInt(value), true),
  };
}

type Member = {
  name: Uint8Array;
  offset: number;
  size: number;
  compressed: number;
  method: number;
  crc: number;
};

// Reserve room in the local header for both sizes before compression starts.
// Only the fields represented by sentinels are present in the ZIP64 directory.
function header(member: Member, central: boolean) {
  const { name, offset, size, compressed, method, crc } = member;
  const wideSize = size >= max32 || compressed >= max32;
  const wideOffset = central && offset >= max32;
  const fields = wideSize ? [size, compressed] : [];
  if (wideOffset) fields.push(offset);
  const extra = central ? (fields.length ? 4 + 8 * fields.length : 0) : 20;
  const base = central ? 46 : 30;
  const p = central ? 6 : 4;
  const h = record(base + name.length + extra, central ? 0x02014b50 : 0x04034b50);
  if (central) {
    h.u16(4, 45);
    h.u32(42, Math.min(offset, max32));
  }
  h.u16(p, fields.length ? 45 : 20);
  h.u16(p + 2, 0x800); // UTF-8
  h.u16(p + 4, method);
  h.u16(p + 8, 0x2821); // 2000-01-01
  h.u32(p + 10, crc);
  h.u32(p + 14, wideSize ? max32 : compressed);
  h.u32(p + 18, wideSize ? max32 : size);
  h.u16(p + 22, name.length);
  h.u16(p + 24, extra);
  h.bytes.set(name, base);
  if (extra) {
    const at = base + name.length;
    h.u16(at, fields.length ? 1 : 0xffff);
    h.u16(at + 2, extra - 4);
    fields.forEach((value, index) => h.u64(at + 4 + index * 8, value));
  }
  return h.bytes;
}

function directoryEnd(count: number, start: number, length: number) {
  const end = record(22, 0x06054b50);
  end.u16(8, Math.min(count, 0xffff));
  end.u16(10, Math.min(count, 0xffff));
  end.u32(12, Math.min(length, max32));
  end.u32(16, Math.min(start, max32));
  if (count < 0xffff && start < max32 && length < max32) return [end.bytes];
  const wide = record(56, 0x06064b50);
  wide.u64(4, 44);
  wide.u16(12, 45);
  wide.u16(14, 45);
  wide.u64(24, count);
  wide.u64(32, count);
  wide.u64(40, length);
  wide.u64(48, start);
  const locator = record(20, 0x07064b50);
  locator.u64(8, start + length);
  locator.u32(16, 1);
  return [wide.bytes, locator.bytes, end.bytes];
}

/** The browser commits the selected file only on close. Keep small entries
 * together, and patch a header on disk only when its body crossed a batch. */
export class OfflineFileWriter implements ByteSink {
  private readonly members = new Map<string, Member>();
  private readonly pending: Uint8Array[] = [];
  private stream?: FileSystemWritableFileStream;
  private flushed = 0;
  private position = 0;

  constructor(private readonly file: FileSystemFileHandle, private readonly check: () => void) {}

  push(chunk: Uint8Array) {
    this.check();
    if (!chunk.length) return;
    this.pending.push(chunk);
    this.position += chunk.byteLength;
    if (!Number.isSafeInteger(this.position)) throw new Error("Invalid offline file size.");
  }

  async waitForCapacity() {
    if (this.position - this.flushed >= batchBytes) await this.flush();
  }

  private async flush() {
    this.check();
    this.stream ??= await this.file.createWritable();
    this.check();
    if (!this.pending.length) return;
    const bytes = new Uint8Array(this.position - this.flushed);
    let at = 0;
    for (const part of this.pending) {
      bytes.set(part, at);
      at += part.length;
    }
    this.pending.length = 0;
    await this.stream.write(bytes);
    this.flushed = this.position;
    this.check();
  }

  async add(name: string, produce: (sink: ByteSink) => Promise<void>, store = false) {
    if (this.members.has(name)) throw new Error("Duplicate offline export member.");
    const entry = store ? new ZipPassThrough(name) : new ZipDeflate(name, { level: 6 });
    const member: Member = {
      name: encoder.encode(name), offset: this.position, size: 0, compressed: 0, crc: 0, method: entry.compression,
    };
    if (!member.name.length || member.name.length > 0xffff || /[\\\0]|(?:^|\/)(?:\.{0,2})(?:\/|$)/.test(name)) {
      throw new Error("Invalid offline export member.");
    }
    const local = header(member, false);
    this.push(local);
    const hash = new Sha256Accumulator();
    entry.ondata = (error, bytes) => {
      if (error) throw error;
      this.push(bytes);
    };
    await produce({
      push: bytes => {
        this.check();
        hash.update(bytes);
        entry.push(bytes, false);
      },
      waitForCapacity: () => this.waitForCapacity(),
    });
    entry.push(new Uint8Array(), true);
    member.compressed = this.position - member.offset - local.length;
    member.size = entry.size;
    member.crc = entry.crc;
    local.set(header(member, false));
    if (member.offset < this.flushed) {
      this.check();
      await this.stream!.write({ type: "write", position: member.offset, data: local });
      await this.stream!.seek(this.flushed);
    }
    await this.waitForCapacity();
    this.members.set(name, member);
    return { sha256: hash.digestHex(), byte_size: entry.size };
  }

  text(name: string, text: string, store = false) {
    return this.add(name, sink => pushText(sink, text), store);
  }

  async finish() {
    if (this.members.size) {
      const start = this.position;
      for (const member of this.members.values()) {
        this.push(header(member, true));
        await this.waitForCapacity();
      }
      for (const part of directoryEnd(this.members.size, start, this.position - start)) this.push(part);
    }
    await this.flush();
    this.check();
    await this.stream!.close();
    return undefined;
  }

  async fail(error: unknown) {
    this.pending.length = 0;
    await this.stream?.abort(error).catch(() => undefined);
  }
}
