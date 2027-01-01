import { loadCompleteTurnWindow, type CompleteTurnWindow } from "../features/conversations/reader-window";
import { assertOfflineAccess, captureOfflineAccess } from "./offline-access";
import { offlineDb, type OfflineMessageRecord } from "./offline-db";
import type { ReaderTurnResponse, RenderBlockRead } from "./types";

type Boundary = Pick<OfflineMessageRecord, "role" | "standalone_answer" | "turn_index">;
const isPrompt = (row: Boundary) => /^(user|prompt|human)$/i.test(row.role);

function turnStarts(rows: Boundary[], prompts: boolean): number[] {
  const numbered = !prompts && rows.some(row => row.turn_index != null);
  const starts = [0];
  for (let i = 1; i < rows.length; i++) {
    const previous = rows[i - 1], row = rows[i];
    if (row.standalone_answer || previous.standalone_answer || (prompts
      ? isPrompt(row)
      : !numbered || row.turn_index == null || row.turn_index !== previous.turn_index)) starts.push(i);
  }
  return starts;
}

/** The compound index orders primary keys without cloning the message bodies.
 * Older copies can lack this index entry or use numeric conversation IDs. */
async function orderedIds(db: typeof offlineDb, id: string): Promise<string[]> {
  const [ids, count] = await Promise.all([
    db.messages.where("[conversation_id+order_key]").between([id, ""], [id, []]).primaryKeys(),
    db.messages.where("conversation_id").equals(id).count(),
  ]);
  if (ids.length && ids.length === count) return ids;
  const order: { id: string; key: string }[] = [];
  await db.messages.each(row => {
    if (String(row.conversation_id) === id) order.push({ id: row.id, key: row.order_key });
  });
  return order.sort((a, b) => a.key.localeCompare(b.key)).map(row => row.id);
}

export async function readOfflineTurnWindow(
  id: string,
  anchor: string | undefined,
  count: number | undefined,
  readBlocks: (messageId: string, includeAttachments: false) => Promise<RenderBlockRead[]>,
  hydrate: (blocks: RenderBlockRead[]) => Promise<RenderBlockRead[]>,
): Promise<CompleteTurnWindow> {
  const db = offlineDb, access = captureOfflineAccess();
  const { window, generation } = await db.transaction("r", [db.conversations, db.messages, db.blocks], async () => {
    const copy = await db.conversations.get(id);
    if (!copy) throw new Error("Conversation is not downloaded.");
    const ids = await orderedIds(db, id);
    const selected = anchor ? ids.indexOf(anchor) : 0;
    if (ids.length && selected < 0) throw new Error("Anchor message not found.");
    const first = Math.max(0, selected - 16);
    const nearby = await db.messages.bulkGet(ids.slice(first, selected + 17));
    const rows = nearby.map(row => {
      if (!row || String(row.conversation_id) !== id) throw new Error("Offline message is unavailable.");
      return row;
    });
    let start = first, starts = turnStarts(rows, true);
    let complete = first === 0 && rows.length === ids.length;
    if (complete) starts = turnStarts(rows, rows.some(isPrompt));

    // A partial sample is conclusive only with a real prompt, a known
    // preceding turn start and a known end. For long turns and old packages
    // with no prompts, project boundary fields in batches, once per window.
    async function completeBoundaries() {
      const boundaries: Boundary[] = [];
      for (let offset = 0; offset < ids.length; offset += 256) {
        for (const row of await db.messages.bulkGet(ids.slice(offset, offset + 256))) {
          if (!row || String(row.conversation_id) !== id) throw new Error("Offline message is unavailable.");
          const { role, turn_index, standalone_answer } = row;
          boundaries.push({ role, turn_index, standalone_answer });
        }
      }
      start = 0;
      starts = turnStarts(boundaries, boundaries.some(isPrompt));
      complete = true;
    }
    let scanning: Promise<void> | undefined;
    const read = async (target?: string): Promise<ReaderTurnResponse> => {
      if (!ids.length) return { conversation_id: id, turn_key: "empty", start_offset: 0, end_offset: 0,
        total_messages: 0, items: [], previous_anchor_message_id: null, next_anchor_message_id: null };
      const index = target ? ids.indexOf(target) : 0;
      if (index < 0) throw new Error("Anchor message not found.");
      let turn = starts.findLastIndex(value => value + start <= index);
      if (!complete && (!rows.some(isPrompt) || (start > 0 && turn < 2)
        || (start + rows.length < ids.length && turn === starts.length - 1))) {
        await (scanning ??= completeBoundaries());
        turn = starts.findLastIndex(value => value <= index);
      }
      const from = start + starts[turn], to = turn + 1 < starts.length ? start + starts[turn + 1] : ids.length;
      const previous = turn ? ids[start + starts[turn - 1]] : null;
      const items: ReaderTurnResponse["items"] = [];
      for (let offset = from; offset < to; offset += 64) {
        const end = Math.min(offset + 64, to);
        const batch = offset >= first && end <= first + rows.length
          ? rows.slice(offset - first, end - first)
          : await db.messages.bulkGet(ids.slice(offset, end));
        items.push(...await Promise.all(batch.map(async (row, n) => {
          if (!row || String(row.conversation_id) !== id) throw new Error("Offline message is unavailable.");
          return { ...row, ordinal: offset + n + 1, render_blocks: await readBlocks(row.id, false),
            content_preview: null, content_truncated: false };
        })));
      }
      return { conversation_id: id, turn_key: `offline:${ids[from]}`, start_offset: from, end_offset: to,
        total_messages: ids.length, items, previous_anchor_message_id: previous, next_anchor_message_id: ids[to] ?? null };
    };
    return { window: await loadCompleteTurnWindow(read, anchor, count), generation: copy.offline_generation };
  });
  // Cache Storage awaits would close the IndexedDB transaction. Hydrate only
  // the selected blocks afterwards and discard results from a replaced copy.
  assertOfflineAccess(access);
  for (const message of window.items) message.render_blocks = await hydrate(message.render_blocks ?? []);
  const current = await db.conversations.get(id);
  assertOfflineAccess(access);
  if (!current || current.offline_generation !== generation) throw new Error("Offline copy changed. Open it again.");
  return window;
}
