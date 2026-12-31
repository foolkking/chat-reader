import { OfflinePackageImportError } from "./offline-archive";
import type { OfflineAttachmentRecord, OfflineConversationRecord, OfflineLibraryDatabase, PackageConversation } from "./offline-db";
import { Sha256Accumulator } from "./offline-sha256";

const stores = ["messages", "headings", "search_documents", "attachments", "annotations"] as const;
type Store = typeof stores[number];
type LocalRow = { kind: Store; id: string; hash: string };
type AssetMode = "none" | "small" | "all";
type AssetProofs = ReadonlyMap<string, Pick<OfflineAttachmentRecord, "id" | "offline_cache_id" | "byte_size">>;
export type OfflineChangeBase = {
  version: 1; account_id: string; conversation_id: string; revision: number; generation: string;
  rows: string; assets: string;
};
export type OfflineChangeManifest = {
  version: 1; account_id: string; conversation_id: string; target_revision: number;
  base: { revision: number; generation: string; rows: number; assets: number; signature: string };
  counts: Record<Store, number>; kept: string;
};

function stale(): never {
  throw new OfflinePackageImportError("OFFLINE_BASE_CHANGED", "Offline copy changed before this update could be applied.");
}
function malformed(): never {
  throw new OfflinePackageImportError("MALFORMED", "Invalid offline change set.");
}

const encoder = new TextEncoder();
function hash(value: Uint8Array | string) {
  const digest = new Sha256Accumulator();
  digest.update(typeof value === "string" ? encoder.encode(value) : value);
  return digest.digestHex();
}

// Match the sorted, compact UTF-8 row written by the server. Unknown fields
// participate too. A different serialization is a miss, never a false hit.
function compact(value: unknown): string {
  if (Array.isArray(value)) return "[" + value.map(compact).join(",") + "]";
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  const row = value as Record<string, unknown>;
  return "{" + Object.keys(row).sort().filter(key => row[key] !== undefined)
    .map(key => JSON.stringify(key) + ":" + compact(row[key])).join(",") + "}";
}

function packed(hashes: string[]) {
  const bytes = new Uint8Array(hashes.length * 32);
  let at = 0;
  for (const digest of hashes) {
    if (!/^[0-9a-f]{64}$/.test(digest)) stale();
    for (let i = 0; i < digest.length; i += 2) bytes[at++] = parseInt(digest.slice(i, i + 2), 16);
  }
  return bytes;
}

function encode64(bytes: Uint8Array) {
  let result = "";
  // Each nonfinal chunk must be a multiple of three bytes.
  for (let i = 0; i < bytes.length; i += 24576) result += btoa(String.fromCharCode(...bytes.subarray(i, i + 24576)));
  return result;
}

function generation(copy: OfflineConversationRecord) {
  return hash(copy.offline_generation ?? copy.downloaded_at);
}

/** Called in the read snapshot when offering and again inside the final
 * read-write transaction. Never retain a conversation's worth of bodies. */
async function inventory(db: OfflineLibraryDatabase, cid: string, check: () => void) {
  const rows: LocalRow[] = [];
  function add(kind: Store, item: { id: string }) {
    check();
    rows.push({ kind, id: item.id, hash: hash(kind + "\n" + compact(item)) });
  }
  const ids = await db.messages.where("conversation_id").equals(cid).primaryKeys();
  let blockCount = 0;
  for (let i = 0; i < ids.length; i += 64) {
    const page = ids.slice(i, i + 64);
    const messages = await db.messages.bulkGet(page);
    const blocks = await db.blocks.where("message_id").anyOf(page).toArray();
    const byMessage = new Map<string, typeof blocks>();
    for (const block of blocks) {
      if (block.conversation_id !== cid) stale();
      const group = byMessage.get(block.message_id) ?? [];
      group.push(block);
      byMessage.set(block.message_id, group);
    }
    blockCount += blocks.length;
    for (const message of messages) {
      if (!message || message.conversation_id !== cid) stale();
      const record = {
        ...message, standalone_answer: undefined,
        render_blocks: (byMessage.get(message.id) ?? []).sort((a, b) => a.block_index - b.block_index)
          .map(block => ({ ...block, key: undefined, conversation_id: undefined, message_id: undefined })),
      };
      add("messages", record);
    }
  }
  if (blockCount !== await db.blocks.where("conversation_id").equals(cid).count()) stale();
  await db.headings.where("conversation_id").equals(cid).each(row => {
    const record = { ...row, conversation_id: undefined };
    add("headings", record);
  });
  await db.searchDocuments.where("conversation_id").equals(cid).each(row => {
    const record = { ...row, conversation_id: undefined };
    add("search_documents", record);
  });
  await db.annotations.where("conversation_id").equals(cid).each(row => add("annotations", row));
  await db.attachments.where("conversation_id").equals(cid).each(row => {
    const record = { ...row, offline_cache_id: undefined, image_display_v1: row.image_display_v1 ?? null,
      image_geometry_v1: row.image_geometry_v1 ?? null };
    add("attachments", record);
  });
  return rows.sort((a, b) => a.hash < b.hash ? -1 : a.hash > b.hash ? 1 : 0);
}

export async function offerOfflineChanges(
  db: OfflineLibraryDatabase, cid: string, account: string | null, assets: AssetProofs, check: () => void,
): Promise<OfflineChangeBase | undefined> {
  if (!account || !/^[0-9a-f-]{36}$/i.test(account)) return;
  return db.transaction("r", [db.conversations, db.messages, db.blocks, db.headings, db.searchDocuments, db.annotations, db.attachments], async () => {
    const local = await db.conversations.get(cid);
    if (!local?.offline_asset_mode || !local.downloaded_at || !Number.isSafeInteger(local.offline_revision)) return;
    const rows = await inventory(db, cid, check);
    return {
      version: 1 as const, account_id: account, conversation_id: cid, revision: local.offline_revision, generation: generation(local),
      rows: encode64(packed(rows.map(row => row.hash))), assets: encode64(packed([...assets.keys()].sort())),
    };
  });
}

export function verifyChangeTarget(
  changes: OfflineChangeManifest | undefined, raw: PackageConversation, account: string | null,
  mode: AssetMode | undefined, local: OfflineConversationRecord | undefined,
) {
  if (!changes || changes.version !== 1 || !changes.base || !changes.counts || typeof changes.kept !== "string"
      || !mode || !["none", "small", "all"].includes(mode) || !Array.isArray(raw.attachments)
      || changes.target_revision !== raw.offline_revision || !Number.isSafeInteger(changes.target_revision)
      || changes.target_revision < changes.base.revision || changes.counts.messages !== raw.message_count) malformed();
  if (!local || !account || changes.account_id !== account || changes.conversation_id !== raw.id
      || local.id !== raw.id || local.offline_revision !== changes.base.revision
      || generation(local) !== changes.base.generation) stale();
  for (const kind of stores) {
    const keys = new Set<string>();
    if (!Number.isSafeInteger(changes.counts[kind]) || changes.counts[kind] < 0) malformed();
    for (const item of raw[kind] ?? []) {
      if (!item || !item.id || typeof item.id !== "string" || keys.has(item.id)
          || ("conversation_id" in item && item.conversation_id !== raw.id)) malformed();
      keys.add(item.id);
    }
  }
  for (const message of raw.messages) {
    const indexes = new Set<number>();
    if (!message.current_version?.id || message.conversation_id !== raw.id || !Array.isArray(message.render_blocks)) malformed();
    for (const block of message.render_blocks) {
      if (!Number.isSafeInteger(block.block_index) || block.block_index < 0 || indexes.has(block.block_index)) malformed();
      indexes.add(block.block_index);
    }
  }
  return changes;
}

/** A zero bit retires exactly the row at that position in the verified
 * inventory. The same transaction writes its replacement, if any. */
export async function removeChangedRows(
  db: OfflineLibraryDatabase, changes: OfflineChangeManifest, raw: PackageConversation,
  mode: AssetMode, assets: AssetProofs, check: () => void,
) {
  const rows = await inventory(db, raw.id, check);
  const { base } = changes;
  if (rows.length !== base.rows || assets.size !== base.assets) stale();
  const signature = hash(["reader-offline-1", changes.account_id, raw.id, mode, base.revision, base.generation,
    hash(packed(rows.map(row => row.hash))), hash(packed([...assets.keys()].sort()))].join("\n"));
  if (signature !== base.signature) stale();
  let mask: string;
  try { mask = atob(changes.kept); } catch { malformed(); }
  if (mask.length !== Math.ceil(rows.length / 8) || btoa(mask) !== changes.kept
      || (rows.length % 8 && mask.charCodeAt(mask.length - 1) >> (rows.length % 8))) malformed();
  const tables = { messages: db.messages, headings: db.headings, search_documents: db.searchDocuments,
    annotations: db.annotations, attachments: db.attachments };
  for (const kind of stores) {
    const updated = (raw[kind] ?? []).map(row => row.id);
    const allowed = new Set(updated);
    const removed: string[] = [];
    let retained = 0;
    rows.forEach((row, i) => {
      if (row.kind !== kind) return;
      if (mask.charCodeAt(i >> 3) & (1 << (i % 8))) {
        if (allowed.has(row.id)) malformed();
        retained++;
      } else removed.push(row.id);
    });
    if (changes.counts[kind] !== retained + updated.length) malformed();
    for (let i = 0; i < updated.length; i += 64) {
      const previous = await tables[kind].bulkGet(updated.slice(i, i + 64));
      if (previous.some(item => item && item.conversation_id !== raw.id)) malformed();
    }
    for (let i = 0; i < removed.length; i += 128) {
      const page = removed.slice(i, i + 128);
      if (kind === "messages") await db.blocks.where("message_id").anyOf(page).delete();
      await tables[kind].bulkDelete(page);
    }
  }
}
