import {NoteAliasContext} from "./note-context";
import { memo, useId } from "react";
import type { RenderBlockRead } from "../../lib/types";
import { InlineHeadingMarkdown, MarkdownRenderer, type MarkdownAttachmentOccurrence, type MarkdownTaskItem } from "./markdown-renderer";
import { AttachmentBlock, embeddedAttachment } from "../attachments/attachment-block";
import { readChatGptRichTextProfile } from "../rich-markdown/chatgpt-rich-text-compatibility";
import { validatedImageDisplay, validatedImageGeometry } from "../../lib/image-display";

export const BlockRenderer = memo(function BlockRenderer({
  block,
  messageId,
  galleryItems,
  taskItems,
  pendingTaskKeys,
  onTaskToggle,
}: {
  block: RenderBlockRead;
  messageId?: string;
  galleryItems?: import("../attachments/attachment-viewer").AttachmentViewerItem[];
  isAssistant?: boolean;
  taskItems?: MarkdownTaskItem[];
  pendingTaskKeys?: ReadonlySet<string>;
  onTaskToggle?: (taskKey: string, checked: boolean) => void;
}) {
  const headingId = `cr-md-heading-${useId()}`;
  if (block.block_type === "image" || block.block_type === "attachment") {
    const attachmentId = readString(block.data.attachmentId);
    if (!attachmentId) return null;
    return (
      <AttachmentBlock
        attachmentId={attachmentId}
        attachment={embeddedAttachment(block.data.attachment, attachmentId)}
        displayMode={readString(block.data.displayMode) ?? (block.block_type === "image" ? "inline" : "card")}
        alt={readString(block.data.alt) ?? undefined}
        caption={readString(block.data.caption) ?? undefined}
        messageId={messageId}
        messageVersionId={readString(block.data.messageVersionId) ?? undefined}
        occurrenceKey={readString(block.data.occurrenceKey) ?? undefined}
        blockIndex={block.block_index}
        displayOrder={readNumber(block.data.displayOrder) ?? undefined}
        galleryItems={galleryItems}
      />
    );
  }
  const text = block.plain_text ?? readText(block);
  const richTextProfile = readChatGptRichTextProfile(block.data.chatGptRichTextProfile);

  if (!text.trim()) {
    return null;
  }

  // Whole-message source detection owns folding. Historical block flags (also
  // present in old offline packages) are not evidence that prose is a summary.

  if (block.block_type === "heading") {
    const level = normalizeHeadingLevel(block.data.level);
    const title = readString(block.data.title) ?? text;
    const baseClass = "reader-heading whitespace-pre-wrap break-words font-semibold tracking-normal text-primary";
    const content = <InlineHeadingMarkdown text={title} richTextProfile={richTextProfile} />;

    if (level === 1) {
      return <h1 id={headingId} className={`${baseClass} reader-heading-1 border-b border-ui pb-2`}>{content}</h1>;
    }
    if (level === 2) {
      return <h2 id={headingId} className={`${baseClass} reader-heading-2`}>{content}</h2>;
    }
    if (level === 3) {
      return <h3 id={headingId} className={`${baseClass} reader-heading-3`}>{content}</h3>;
    }
    if (level === 5) return <h5 id={headingId} className={`${baseClass} reader-heading-5`}>{content}</h5>;
    if (level === 6) return <h6 id={headingId} className={`${baseClass} reader-heading-6`}>{content}</h6>;
    return <h4 id={headingId} className={`${baseClass} reader-heading-4`}>{content}</h4>;
  }

  if (block.block_type === "code") {
    const code = readString(block.data.code) ?? text;
    const language = readString(block.data.language);
    return <MarkdownRenderer text={`\`\`\`${language ?? ""}\n${code}\n\`\`\``} isAssistant={false} scopeId={`${messageId ?? "message"}-${block.id ?? block.block_index}`} />;
  }

  return <NoteAliasContext.Provider value={block.data.readerNoteAliases as Readonly<Record<string,number>>|undefined}><MarkdownRenderer text={text} isAssistant={false} taskItems={taskItems} pendingTaskKeys={pendingTaskKeys} onTaskToggle={onTaskToggle} attachmentOccurrences={readAttachmentOccurrences(block.data.attachmentOccurrences)} scopeId={`${messageId ?? "message"}-${block.id ?? block.block_index}`} richTextProfile={richTextProfile} /></NoteAliasContext.Provider>;
}, (previous, next) => previous.block === next.block
  && previous.messageId === next.messageId
  && previous.galleryItems === next.galleryItems
  && previous.isAssistant === next.isAssistant
  && previous.taskItems === next.taskItems
  && previous.pendingTaskKeys === next.pendingTaskKeys
  && previous.onTaskToggle === next.onTaskToggle);

function readNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function normalizeHeadingLevel(value: unknown): 1 | 2 | 3 | 4 | 5 | 6 {
  const level = typeof value === "number" ? value : Number(value);
  if (level === 1 || level === 2 || level === 3 || level === 4 || level === 5 || level === 6) {
    return level;
  }
  return 3;
}

function readText(block: RenderBlockRead): string {
  return readString(block.data.text) ?? readString(block.data.title) ?? readString(block.data.code) ?? "";
}

function readString(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

function readAttachmentOccurrences(value: unknown): MarkdownAttachmentOccurrence[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) => {
    if (!item || typeof item !== "object") return [];
    const attachmentId = readString((item as Record<string, unknown>).attachmentId);
    const occurrenceKey = readString((item as Record<string, unknown>).occurrenceKey);
    const contentUrl = readString((item as Record<string, unknown>).contentUrl);
    const downloadUrl = readString((item as Record<string, unknown>).downloadUrl);
    const mimeType = readString((item as Record<string, unknown>).mimeType);
    const alt = readString((item as Record<string, unknown>).alt);
    const caption = readString((item as Record<string, unknown>).caption);
    const imageDisplay = validatedImageDisplay((item as Record<string, unknown>).imageDisplay,
      readString((item as Record<string, unknown>).sourceSha256) ?? undefined);
    const sourceSha256 = readString((item as Record<string, unknown>).sourceSha256) ?? undefined;
    const imageGeometry = validatedImageGeometry((item as Record<string, unknown>).imageGeometry, sourceSha256);
    return attachmentId && occurrenceKey
      ? [{ attachmentId, occurrenceKey, contentUrl, downloadUrl, mimeType, alt, caption, imageDisplay, imageGeometry, sourceSha256 }]
      : [];
  });
}
