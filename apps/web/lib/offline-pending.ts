import { OfflineZipWriter, pushText, type ByteSink } from "./offline-export-stream";
import { getActiveOfflineStorageContext, offlineDb } from "./offline-db";
import { assertOfflineAccess, captureOfflineAccess } from "./offline-access";
import type { NotebookDraft } from "./notebook-drafts";
import type { ContinuationDraft, SavedContinuationDraft } from "./continuation-drafts";
import type { ConflictMarker } from "./offline-conflicts";
import type { PreferenceSyncState } from "./preference-sync";
import type { SavedSupportDraft } from "./support-drafts";
import type { StoredCommentDraft } from "./annotation-comment-drafts";
import type { SourceDraft } from "../features/editing/use-source-draft";

export class OfflinePendingChangedError extends Error {
  constructor() { super("Local changes changed. Review them before continuing."); this.name = "OfflinePendingChangedError"; }
}
export async function readOfflinePending(conversationIds?: string[]) {
  const db = offlineDb, access = captureOfflineAccess(), userId = getActiveOfflineStorageContext().userId;
  const included = (id: string) => !conversationIds || conversationIds.includes(id);
  const data = await db.transaction("r", [db.outbox, db.settings, db.annotations, db.notebooks, db.readingPositions], async () => {
    const preferenceState = !conversationIds ? (await db.settings.get("account-preferences:v1"))?.value as PreferenceSyncState | undefined : undefined;
    const preferences = preferenceState && Object.keys(preferenceState.changes).length ? { changes: preferenceState.changes, conflicts: preferenceState.conflicts, flight: preferenceState.flight, server: preferenceState.server } : null;
    const operations = await db.outbox.filter((row) => included(row.conversation_id)).sortBy("queued_at");
    const conflicts = await db.settings.where("key").startsWith("sync-conflict:").filter((row) => included((row.value as ConflictMarker).conversation_id)).toArray();
    const conflictKeys = new Set(conflicts.map((row) => row.key));
    const resolutionDrafts = await db.settings.where("key").startsWith("sync-resolution-draft:")
      .filter((row) => conflictKeys.has(row.key.slice("sync-resolution-draft:".length))).toArray();
    const drafts = await db.settings.where("key").startsWith("notebook-draft:").filter((row) => included((row.value as NotebookDraft).conversation_id)).toArray();
    const commentDrafts = await db.settings.where("key").startsWith("annotation-comment-draft:").filter((row) => included((row.value as StoredCommentDraft).conversation_id)).toArray() as Array<{ key: string; value: StoredCommentDraft }>;
    const continuationDrafts = await db.settings.where("key").startsWith("continuation-draft:").filter((row) => included((row.value as ContinuationDraft).conversation_id)).toArray() as SavedContinuationDraft[];
    const supportDrafts = !conversationIds ? await db.settings.where("key").startsWith("support-draft:").toArray() as SavedSupportDraft[] : [];
    const sourceDrafts = await db.settings.where("key").startsWith("source-editor-draft:").filter(row => included((row.value as SourceDraft).conversation_id)).toArray() as Array<{ key: string; value: SourceDraft }>;
    const ids = new Set([...operations.map((row) => row.conversation_id), ...conflicts.map((row) => (row.value as ConflictMarker).conversation_id), ...drafts.map((row) => (row.value as NotebookDraft).conversation_id), ...commentDrafts.map(row => row.value.conversation_id), ...continuationDrafts.map(row => row.value.conversation_id)]);
    const annotations = ids.size ? await db.annotations.where("conversation_id").anyOf([...ids]).toArray() : [];
    const notebooks = ids.size ? await db.notebooks.where("conversation_id").anyOf([...ids]).toArray() : [];
    const readingPositions = ids.size ? (await db.readingPositions.bulkGet([...ids])).filter(Boolean) : [];
    return { operations, conflicts, drafts, commentDrafts, continuationDrafts, supportDrafts, sourceDrafts, resolutionDrafts, annotations, notebooks, preferences, readingPositions };
  });
  assertOfflineAccess(access);
  const canonical = JSON.stringify({ userId, ...data, operations: data.operations.map(({ attempts: _a, last_error: _e, retry_after: _r, submitted: _s, ...row }) => row) });
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(canonical));
  assertOfflineAccess(access);
  return { ...data, userId, fingerprint: Array.from(new Uint8Array(digest), (value) => value.toString(16).padStart(2, "0")).join(""), count: data.operations.length + data.conflicts.length + data.drafts.length + data.commentDrafts.length + data.continuationDrafts.length + data.supportDrafts.length + data.sourceDrafts.length + Object.keys(data.preferences?.changes ?? {}).length };
}
export type OfflinePendingSnapshot = Awaited<ReturnType<typeof readOfflinePending>>;

async function writePendingJson(sink: ByteSink, snapshot: OfflinePendingSnapshot) {
  const data = {
    format: "chat-reader-unsynced-changes", version: 1, exported_at: new Date().toISOString(),
    operations: snapshot.operations, conflicts: snapshot.conflicts, drafts: snapshot.drafts,
    comment_drafts: snapshot.commentDrafts, continuation_drafts: snapshot.continuationDrafts,
    support_drafts: snapshot.supportDrafts, source_drafts: snapshot.sourceDrafts,
    resolution_drafts: snapshot.resolutionDrafts, annotations: snapshot.annotations, notebooks: snapshot.notebooks,
    preferences: snapshot.preferences, reading_positions: snapshot.readingPositions,
  };
  await pushText(sink, "{");
  for (const [index, [key, value]] of Object.entries(data).entries()) {
    await pushText(sink, `${index ? "," : ""}\n  ${JSON.stringify(key)}: `);
    if (!Array.isArray(value)) {
      await pushText(sink, JSON.stringify(value));
      continue;
    }
    await pushText(sink, "[");
    for (const [i, row] of value.entries()) {
      await pushText(sink, `${i ? "," : ""}\n    ${JSON.stringify(row) ?? "null"}`);
    }
    await pushText(sink, value.length ? "\n  ]" : "]");
  }
  await pushText(sink, "\n}");
}

function* recoveryNotes(snapshot: OfflinePendingSnapshot) {
  const blocks = (items: Array<{ type: string; markdown?: string | null; annotation_id?: string | null }>) => items.map((item) => item.type === "markdown" ? item.markdown ?? "" : `[Annotation reference: ${item.annotation_id}]`).join("\n\n");
  yield "# Unsynced changes / 未同步修改";
  yield "This is a readable recovery copy, not a .cr archive. Copy text back into a notebook or annotation when needed. / 这是可读恢复副本，不是 .cr 归档；可将正文复制回笔记或批注。";
  yield "## Notebooks / 笔记";
  for (const note of snapshot.notebooks) yield `### ${note.title ?? "Untitled"}\n\n${blocks(note.blocks)}`;
  yield "## Local drafts / 本机草稿";
  for (const row of snapshot.drafts) {
    const draft = row.value as NotebookDraft;
    yield `### ${draft.title || "Untitled"}\n\n${blocks(draft.blocks)}`;
  }
  yield "## Annotations / 批注";
  for (const row of snapshot.resolutionDrafts) {
    const draft = row.value as { title?: string; blocks?: Parameters<typeof blocks>[0]; comment_markdown?: string };
    yield `### Merge draft / 合并草稿\n\n${draft.title ?? ""}\n\n${draft.blocks ? blocks(draft.blocks) : draft.comment_markdown ?? ""}`;
  }
  for (const item of snapshot.annotations) yield `### ${item.is_deleted ? "Deletion / 删除" : "Annotation / 批注"}\n\n${item.quote ?? ""}\n\n${item.comment_markdown}`;
  yield "## Comment drafts / 评论草稿";
  for (const row of snapshot.commentDrafts) yield `### Unsaved comment / 未保存评论\n\n${row.value.text}`;
  yield "## Support drafts / 求助草稿";
  for (const row of snapshot.supportDrafts) yield `### ${row.value.title || "Request / 请求"}\n\n${row.value.body}`;
  yield "## Source drafts / 正文编辑草稿";
  for (const row of snapshot.sourceDrafts) yield `### Version ${row.value.base_version}\n\n${row.value.text}`;
  yield "## Preferences / 偏好";
  for (const [key, change] of Object.entries(snapshot.preferences?.changes ?? {})) yield `- ${key}: ${JSON.stringify(change?.value)}`;
  yield "Conflict intentions, pending deletions and exact anchors are also retained in changes.json. / 冲突意图、待同步删除及精确锚点同时保存在 changes.json。";
}

export async function exportOfflinePending(snapshot: OfflinePendingSnapshot): Promise<Blob> {
  const access = captureOfflineAccess();
  if (snapshot.userId !== getActiveOfflineStorageContext().userId) throw new OfflinePendingChangedError();
  // Export only the reviewed snapshot. No credentials, attachment payloads or
  // state changes, even if writing a later member fails.
  const zip = new OfflineZipWriter(() => assertOfflineAccess(access));
  try {
    await zip.add("changes.json", sink => writePendingJson(sink, snapshot));
    await zip.add("notes.md", async sink => {
      let first = true;
      for (const part of recoveryNotes(snapshot)) {
        if (!first) await pushText(sink, "\n\n");
        await pushText(sink, part);
        first = false;
      }
    });
    for (const [index, row] of snapshot.continuationDrafts.entries()) {
      const member = row.value.member === "current" ? "current.md" : "index.json";
      await zip.text(`continuation-drafts/${index + 1}/${member}`, row.value.text, true);
    }
    return await zip.finish();
  } catch (error) {
    zip.fail(error);
    throw error;
  }
}
