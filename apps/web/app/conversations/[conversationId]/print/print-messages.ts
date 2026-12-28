import type { ConversationDetail, MessageListItem } from "../../../../lib/types";

const PAGE_SIZE = 200;
export type PrintRange = { first: number; last: number };
export class PrintSnapshotChanged extends Error {}

export async function loadPrintMessages(
  detail: ConversationDetail,
  range: PrintRange,
  signal: AbortSignal,
  loadPage: (offset: number, limit: number, signal: AbortSignal) => Promise<MessageListItem[]>,
  refresh: (signal: AbortSignal) => Promise<ConversationDetail>,
  progress: (count: number) => void,
) {
  const { first, last } = range;
  if (!Number.isSafeInteger(first) || !Number.isSafeInteger(last) || first < 1 || first > last || last > detail.message_count) {
    throw new RangeError("Invalid print range");
  }
  const messages: MessageListItem[] = [];
  const seen = new Set<string>();
  for (let offset = first - 1; offset < last;) {
    signal.throwIfAborted();
    const limit = Math.min(PAGE_SIZE, last - offset);
    const page = await loadPage(offset, limit, signal);
    signal.throwIfAborted();
    if (page.length !== limit) throw new PrintSnapshotChanged();
    for (const item of page) {
      if (item.conversation_id !== detail.id || !item.id || seen.has(item.id)
          || !item.current_version || item.content_truncated || (item.render_blocks?.length ?? 0) !== item.block_count) {
        throw new PrintSnapshotChanged();
      }
      seen.add(item.id);
      messages.push({ ...item, ordinal: first + messages.length });
    }
    offset += page.length;
    progress(messages.length);
  }
  // An edit, deletion or insertion can shift offsets without affecting the
  // number of items returned by an individual page. Never print a mixed draft.
  const current = await refresh(signal);
  signal.throwIfAborted();
  if (current.id !== detail.id || current.offline_revision !== detail.offline_revision
      || current.message_count !== detail.message_count || current.content_hash !== detail.content_hash) {
    throw new PrintSnapshotChanged();
  }
  return messages;
}
