import { ApiRequestError, getConversationDialogueIndex } from "../../lib/api";
import type { DialogueIndexItem } from "../../lib/types";

export const timelineSize = 100;

function changed(): never {
  throw new ApiRequestError("Source changed", 409, "dialogue-index", "SPLIT_SOURCE_CHANGED");
}

function missingAnchor(): never {
  throw new ApiRequestError("Selected message unavailable", 409, "dialogue-index", "SPLIT_ANCHOR_MISSING");
}

/** One open dialog. Retain the visible page and chosen anchors, not the entire transcript. */
export class SplitIndex {
  private snapshot?: { total: number; revision?: number };
  private anchors = new Map<number, DialogueIndexItem>();
  private endpoints = new Map<number, DialogueIndexItem>();

  constructor(private readonly conversationId: string, private readonly signal: AbortSignal) {}

  get total() { return this.snapshot?.total ?? 0; }
  get revision() { return this.snapshot?.revision; }

  private async read(offset: number, limit: number, anchorMessageId?: string) {
    const result = await getConversationDialogueIndex(this.conversationId, {
      offset, limit, anchorMessageId, signal: this.signal,
    });
    const revision = result.source_revision ?? undefined;
    this.snapshot ??= { total: result.total, revision };
    if (this.signal.aborted || result.conversation_id !== this.conversationId ||
        result.total !== this.total || revision !== this.revision ||
        (!anchorMessageId && result.offset !== offset) ||
        result.items.length !== Math.min(limit, this.total - result.offset) ||
        result.items.some((item, i) => item.ordinal !== result.offset + i + 1) ||
        result.has_more !== (result.offset + result.items.length < this.total)) changed();
    return result.items;
  }

  async open(selected: Set<string>) {
    const first = await this.page(0);
    const remember = (items: DialogueIndexItem[]) => {
      for (const item of items) {
        if (selected.delete(item.message_id)) this.anchors.set(item.ordinal, item);
      }
    };
    remember(first);
    if (selected.size && first.length === this.total) missingAnchor();
    // Normal Reader selections only need the selected anchors. For a large
    // selection use batched reads, retaining only IDs actually requested.
    if (selected.size <= 4) {
      for (const id of [...selected]) {
        try {
          remember(await this.read(0, 1, id));
        } catch (error) {
          // A conversation-level 404 can also mean lost access.
          if (error instanceof ApiRequestError && error.status === 404 && error.message === "Anchor message not found.") missingAnchor();
          throw error;
        }
      }
    } else {
      for (let offset = first.length; selected.size && offset < this.total; offset += 500) {
        remember(await this.read(offset, 500));
      }
    }
    if (selected.size) missingAnchor();
    const chosen = [...this.anchors.values()].sort((a, b) => a.ordinal - b.ordinal);
    const page = Math.floor(((chosen[0]?.ordinal ?? 1) - 1) / timelineSize);
    return { page, items: page ? await this.page(page) : first, chosen };
  }

  page(page: number) {
    return this.read(page * timelineSize, timelineSize);
  }

  previews() {
    return [...this.endpoints.values()];
  }

  async resolve(ordinal: number, visible: DialogueIndexItem[]) {
    const anchor = visible.find(row => row.ordinal === ordinal) ?? this.anchors.get(ordinal)
      ?? this.endpoints.get(ordinal) ?? (await this.read(ordinal - 1, 1))[0];
    if (!anchor) changed();
    this.endpoints.delete(ordinal);
    this.endpoints.set(ordinal, anchor);
    if (this.endpoints.size > 2) this.endpoints.delete(this.endpoints.keys().next().value!);
    return anchor.message_id;
  }
}
