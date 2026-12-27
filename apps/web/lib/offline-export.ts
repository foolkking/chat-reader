import { assertOfflineAccess, captureOfflineAccess } from "./offline-access";
import {
  getOfflineAttachmentResponse,
  offlineDb,
  type OfflineAttachmentRecord,
  type OfflineConversationRecord,
  type OfflineMessageRecord,
} from "./offline-db";
import { assertOfflineExportSize, OfflineBlobStream, OfflineZipWriter, pushText, type ByteSink } from "./offline-export-stream";
import type { OfflineFileWriter } from "./offline-file-writer";
import { Sha256Accumulator } from "./offline-sha256";
import type { AnnotationRead, MessageListItem, NotebookRead } from "./types";
import { readOfflineContinuation } from "./offline-continuation";
import { annotationDocumentHeader, annotationDocumentEntry, type AnnotationDocumentRecord } from "./annotation-document";

export type OfflineExportFormat = "context" | "canjson" | "markdown";

export type OfflineExportOptions = {
  format: OfflineExportFormat;
  includeAttachments: boolean;
  includeDescription: boolean;
  includeAnnotations: boolean;
  includeNotebook: boolean;
  includeContinuation?: boolean;
  signal?: AbortSignal;
  openFile?: (check: () => void) => Promise<OfflineFileWriter>;
};

export type OfflineExportResult = {
  blob: Blob | undefined;
  filename: string;
  contextPackage: boolean;
  missingAttachmentCount: number;
  unavailableAnnotationAnchorCount: number;
};

type ExportChecksum = { sha256: string; byte_size: number };

async function consumeAttachment(response: Response, size: number, check: () => void, sink: ByteSink): Promise<boolean> {
  const reader = response.body?.getReader();
  if (!reader) return size === 0;
  let bytes = 0;
  try {
    while (true) {
      check();
      const { done, value } = await reader.read();
      if (done) return bytes === size;
      if (value.byteLength > size - bytes) return false;
      bytes += value.byteLength;
      for (let offset = 0; offset < value.length; offset += 256 * 1024) {
        check();
        sink.push(value.subarray(offset, offset + 256 * 1024));
        await sink.waitForCapacity();
      }
    }
  } finally {
    void reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}

export async function exportOfflineConversation(conversationId: string, options: OfflineExportOptions): Promise<OfflineExportResult> {
  const access = captureOfflineAccess();
  const check = () => {
    options.signal?.throwIfAborted();
    assertOfflineAccess(access);
  };
  // Open the picker during the original click, with the account epoch already
  // captured. No writable file is created until the first buffered flush.
  check();
  const file = await options.openFile?.(check);
  check();
  const db = offlineDb;
  const snapshot = await db.transaction("r", [db.conversations, db.messages, db.annotations, db.notebooks, db.attachments], async () => {
    const conversation = await db.conversations.get(conversationId);
    if (!conversation) throw new Error("Offline conversation was not found.");
    const [messages, annotations, notebook, attachments] = await Promise.all([
      db.messages.where("conversation_id").equals(conversationId).sortBy("order_key"),
      options.includeAnnotations ? db.annotations.where("conversation_id").equals(conversationId).toArray() : Promise.resolve([]),
      options.includeNotebook ? db.notebooks.where("conversation_id").equals(conversationId).first() : Promise.resolve(undefined),
      db.attachments.where("conversation_id").equals(conversationId).toArray(),
    ]);
    return { conversation, messages, annotations, notebook, attachments };
  });
  const { conversation, messages, annotations, notebook, attachments } = snapshot;
  check();
  const unavailableAnnotationAnchorCount = options.format !== "markdown" ? unavailableAnnotationAnchors(messages, annotations).size : 0;
  const exportedAt = new Date().toISOString();
  const safeTitle = safeFilename(conversation.display_title || conversation.title);

  const objectPaths = new Map<string, string>();
  const fileChecksums: Record<string, ExportChecksum> = {};
  const validAttachments: Array<{ attachment: OfflineAttachmentRecord; path: string }> = [];
  const checkedPaths = new Set<string>();
  let missingAttachmentCount = 0;
  let totalBytes = 0;
  if (options.includeAttachments) {
    for (const attachment of attachments) {
      check();
      const response = await getOfflineAttachmentResponse(attachment);
      const hash = new Sha256Accumulator();
      if (!response || !await consumeAttachment(response, attachment.byte_size, check, {
        push: chunk => hash.update(chunk), waitForCapacity: async () => undefined,
      }) || hash.digestHex() !== attachment.sha256.toLowerCase()) {
        missingAttachmentCount++;
        continue;
      }
      const digest = attachment.sha256.toLowerCase();
      let path = options.format !== "markdown"
        ? `assets/objects/${digest.slice(0, 2)}/${digest}`
        : `attachments/${attachment.id.slice(0, 8)}-${safeFilename(attachment.display_name)}`;
      if (options.format === "markdown" && checkedPaths.has(path)) path = `attachments/${attachment.id}-${safeFilename(attachment.display_name)}`;
      objectPaths.set(attachment.id, path);
      if (checkedPaths.has(path)) continue;
      checkedPaths.add(path);
      validAttachments.push({ attachment, path });
      totalBytes += attachment.byte_size;
    }
  }

  check();
  if (!options.includeAttachments && options.format !== "context") {
    const contentType = options.format === "canjson"
      ? "application/x-ndjson;charset=utf-8"
      : "text/markdown;charset=utf-8";
    const plain = file ?? new OfflineBlobStream(contentType, check);
    try {
      if (options.format === "canjson") {
        await writeCanJson(plain, conversation, messages, annotations, notebook, attachments, options, exportedAt, objectPaths);
      } else {
        await writeMarkdown(plain, conversation, messages, annotations, notebook, attachments, options, exportedAt, objectPaths);
      }
      return {
        blob: await plain.finish(),
        filename: `${safeTitle}${options.format === "canjson" ? ".canonical.jsonl" : ".md"}`,
        contextPackage: false,
        missingAttachmentCount: 0,
        unavailableAnnotationAnchorCount,
      };
    } catch (error) {
      await plain.fail(error);
      throw error;
    }
  }

  const zip = file ?? new OfflineZipWriter(check);
  const annotationRecords: AnnotationDocumentRecord[] = [];
  try {
    // Reopen each validated response instead of teeing it or retaining its bytes.
    // A changed cache entry must fail the export before any Blob is returned.
    for (const { attachment, path } of validAttachments) {
      check();
      const response = await getOfflineAttachmentResponse(attachment);
      if (!response) throw new Error("Offline attachment disappeared during export.");
      const checksum = await zip.add(path, async sink => {
        if (!await consumeAttachment(response, attachment.byte_size, check, sink)) throw new Error("Offline attachment size changed.");
      }, true);
      if (checksum.sha256 !== attachment.sha256.toLowerCase()) throw new Error("Offline attachment changed during export.");
      fileChecksums[path] = checksum;
    }

    const contextPackage = options.format !== "markdown";
    if (options.format === "markdown") {
      await zip.add("conversation.md", sink => writeMarkdown(sink, conversation, messages, annotations, notebook, attachments, options, exportedAt, objectPaths));
    } else {
      fileChecksums["conversation.canjsonl"] = await zip.add("conversation.canjsonl", sink =>
        writeCanJson(sink, conversation, messages, annotations, notebook, attachments, options, exportedAt, objectPaths, annotationRecords));
      if (options.includeAnnotations) {
        fileChecksums["annotations.md"] = await zip.add("annotations.md", async sink => {
          await pushText(sink, annotationDocumentHeader(conversation.display_title || conversation.title, exportedAt, annotationRecords.length, "export_scope", "offline_snapshot"));
          for (const [index, record] of annotationRecords.entries()) await pushText(sink, annotationDocumentEntry(record, index + 1));
        });
      }
      let continuation: Record<string, unknown> | undefined;
      let continuationStatus = "none";
      if (options.includeContinuation !== false && conversation.continuation) {
        const saved = await readOfflineContinuation(conversation.continuation).catch(() => undefined);
        if (saved) {
          continuation = { ...saved.metadata };
          for (const name of ["current", "index"] as const) {
            const member = saved.members[name];
            if (!member) continue;
            const path = `continuation/${name === "current" ? "current.md" : "index.json"}`;
            fileChecksums[path] = await zip.text(path, member.text);
            continuation[name] = path;
          }
          continuationStatus = Object.keys(continuation).length ? "included_without_validation" : "none";
        } else {
          continuationStatus = "unavailable";
        }
      } else if (options.includeContinuation === false) continuationStatus = "omitted_by_request";
      const physicalObjects = new Set(attachments.map((attachment) => attachment.sha256)).size;
      const referenceCount = attachments.reduce((count, attachment) => count + (attachment.occurrences?.length ?? 0), 0);
      const completeness = !attachments.length ? "none" : !options.includeAttachments || missingAttachmentCount > 0 ? "partial" : "complete";
      const manifest = `${JSON.stringify({
        format: "chat-reader-context-package",
        format_version: "1.1",
        entrypoint: "conversation.canjsonl",
        conversation: {
          id: conversation.id,
          title: conversation.display_title,
          message_count: messages.length,
          conversation_revision: conversation.offline_revision,
          current_versions_only: true,
        },
        conversation_completeness: "complete",
        asset_completeness: completeness,
        attachments: {
          requested: options.includeAttachments,
          policy: options.includeAttachments ? "include" : "metadata_only",
          omitted_object_count: options.includeAttachments ? 0 : physicalObjects,
          metadata_included: true,
          binary_objects_included: validAttachments.length > 0,
          record_count: attachments.length,
          reference_count: referenceCount,
          resolved_attachment_count: objectPaths.size,
          physical_object_count: physicalObjects,
          available_object_count: checkedPaths.size,
          missing_object_count: missingAttachmentCount,
          excluded_object_count: 0,
          completeness,
          total_available_bytes: totalBytes,
        },
        included_content: {
          conversation_description: options.includeDescription,
          annotations: options.includeAnnotations,
          annotation_document: options.includeAnnotations,
          notebook: options.includeNotebook,
          source_refs: messages.some((message) => (message.source_refs?.length ?? 0) > 0),
          project_context: options.includeDescription && Boolean(conversation.project_context),
        },
        files: fileChecksums,
        ...(continuation ? { continuation } : {}),
        extensions: {
          chat_reader_continuation_export: { version: 1, status: continuationStatus },
          chat_reader_annotation_export: {
            version: 1,
            status: options.includeAnnotations ? "included" : "omitted_by_request",
            ...(options.includeAnnotations ? { path: "annotations.md", media_type: "text/markdown", count: annotationRecords.length, source: "conversation.canjsonl", scope: "export_scope" } : {}),
          },
        },
      }, null, 2)}\n`;
      await zip.text("manifest.json", manifest);
    }
    return {
      blob: await zip.finish(),
      filename: `${safeTitle}${contextPackage ? ".context.zip" : "-markdown.zip"}`,
      contextPackage,
      missingAttachmentCount,
      unavailableAnnotationAnchorCount,
    };
  } catch (error) {
    await zip.fail(error);
    throw error;
  }
}

function unavailableAnnotationAnchors(messages: OfflineMessageRecord[], annotations: AnnotationRead[]): Set<string> {
  const versions = new Map(messages.map(message => [message.id, new Set([
    message.current_version?.id, ...(message.annotation_versions ?? []).map(version => version.id),
  ])]));
  return new Set(annotations.filter(annotation => !annotation.is_deleted && annotation.message_id
    && versions.has(annotation.message_id) && annotation.message_version_id
    && !versions.get(annotation.message_id)!.has(annotation.message_version_id)).map(annotation => annotation.id));
}

async function writeCanJson(
  sink: ByteSink,
  conversation: OfflineConversationRecord,
  messages: OfflineMessageRecord[],
  annotations: AnnotationRead[],
  notebook: NotebookRead | undefined,
  attachments: OfflineAttachmentRecord[],
  options: OfflineExportOptions,
  exportedAt: string,
  objectPaths: Map<string, string>,
  annotationRecords?: AnnotationDocumentRecord[],
): Promise<void> {
  const exportedMessages = new Map(messages.map(message => [message.id, message]));
  const sequence = new Map(messages.map((message, index) => [message.id, index + 1]));
  const includedAnnotations = options.includeAnnotations ? annotations.filter(annotation => !annotation.is_deleted).sort((left, right) => {
    const seq = (item: AnnotationRead) => sequence.get(item.message_id ?? "") ?? Infinity;
    return seq(left) - seq(right)
      || (left.start_block_index ?? Infinity) - (right.start_block_index ?? Infinity)
      || (left.start_offset ?? Infinity) - (right.start_offset ?? Infinity)
      || left.created_at.localeCompare(right.created_at) || left.id.localeCompare(right.id);
  }) : [];
  const anchorIds = new Set(includedAnnotations.map(annotation => annotation.message_version_id));
  const annotationVersions = messages.flatMap(message => (message.annotation_versions ?? [])
    .filter(version => anchorIds.has(version.id) && version.id !== message.current_version?.id)
    .map(version => ({ message, version })));
  const unavailableAnchors = unavailableAnnotationAnchors(messages, includedAnnotations);
  let recordCount = 0;
  const writeRecord = async (record: Record<string, unknown>): Promise<void> => {
    recordCount += 1;
    await pushText(sink, `${JSON.stringify(record)}\n`);
  };
  await writeRecord({
    record_type: "manifest",
    format: "chat-reader-canonical-jsonl",
    version: 2,
    exported_at: exportedAt,
    conversation: {
      id: conversation.id,
      title: conversation.title,
      display_title: conversation.display_title,
      ...(options.includeDescription ? { description_markdown: conversation.description_markdown } : {}),
      source_type: conversation.source_type,
      source_profile: conversation.source_profile,
      created_at: conversation.created_at,
      updated_at: conversation.updated_at,
    },
    selection: { scope: "all_current_messages", message_count: messages.length },
    content: { format: "markdown", versions: annotationVersions.length ? "current_plus_annotation_anchors" : "current_only",
      attachments: options.includeAttachments ? "metadata_and_objects" : "metadata_only" },
    extensions: { chat_reader_offline_snapshot: {
      version: 1,
      project_context: !options.includeDescription ? "omitted_by_request" : conversation.project_context === undefined ? "unavailable" : conversation.project_context ? "included" : "none",
      unavailable_annotation_anchor_count: unavailableAnchors.size,
    } },
  });
  if (options.includeDescription && conversation.project_context) await writeRecord(conversation.project_context);
  for (const [index, message] of messages.entries()) {
    const version = message.current_version;
    await writeRecord({
      record_type: "message",
      id: message.id,
      seq: index + 1,
      order_key: message.order_key,
      role: message.role,
      author_label: message.author_label ?? null,
      turn_index: message.turn_index ?? null,
      created_at: message.created_at ?? null,
      current_version: {
        id: version?.id ?? `${message.id}-offline-current`,
        number: version?.version_number ?? 1,
        content_markdown: version?.display_text ?? version?.plain_text ?? message.content_preview ?? "",
        content_hash: version?.content_hash ?? null,
        edit_type: version?.edit_type ?? "offline_snapshot",
        edit_reason: null,
        created_at: version?.created_at ?? message.created_at ?? null,
        based_on_version_id: null,
        normalizer_version: "offline-package-v3",
        markdown_parser_version: "offline-package-v3",
        block_builder_version: "offline-package-v3",
        search_document_version: "offline-package-v3",
      },
    });
    for (const ref of message.source_refs ?? []) {
      await writeRecord({ ...ref, record_type: "source_ref", message_id: message.id });
    }
  }
  for (const { message, version } of annotationVersions) {
    await writeRecord({ record_type: "message_version", message_id: message.id, id: version.id,
      number: version.version_number, content_markdown: version.display_text ?? version.plain_text,
      content_hash: version.content_hash, edit_type: version.edit_type, created_at: version.created_at,
      based_on_version_id: null });
  }
  if (options.includeAnnotations) {
    // Keep the legacy in-memory projection budget. Direct-to-file JSONL
    // never creates an annotations.md member.
    const encoder = !annotationRecords && sink instanceof OfflineBlobStream ? new TextEncoder() : null;
    let annotationBytes = encoder?.encode(annotationDocumentHeader(conversation.display_title || conversation.title,
      exportedAt, includedAnnotations.length, "export_scope", "offline_snapshot")).byteLength ?? 0;
    for (const [index, annotation] of includedAnnotations.entries()) {
      const message = annotation.message_id ? exportedMessages.get(annotation.message_id) : undefined;
      const anchorAvailable = Boolean(message) && !unavailableAnchors.has(annotation.id);
      const record = {
        record_type: "annotation",
        id: annotation.id,
        message_id: message ? annotation.message_id : null,
        message_seq: message ? sequence.get(message.id)! : null,
        message_role: message?.role ?? null,
        version_id: anchorAvailable ? annotation.message_version_id : null,
        // Legacy packages lack anchor bodies. Keep the annotation and original
        // locator explicitly, without inventing a link to the current version.
        ...(!anchorAvailable ? { unavailable_anchor_version_id: annotation.message_version_id } : {}),
        ...(!anchorAvailable ? { unavailable_anchor: { message_id: annotation.message_id, version_id: annotation.message_version_id } } : {}),
        start_block_index: annotation.start_block_index,
        start_offset: annotation.start_offset,
        end_block_index: annotation.end_block_index,
        end_offset: annotation.end_offset,
        quoted_text: annotation.quote,
        annotation_type: annotation.annotation_type,
        color: annotation.color,
        comment_markdown: annotation.comment_markdown,
        anchor_status: annotation.anchor_status,
        created_at: new Date(annotation.created_at).toISOString(),
        updated_at: new Date(annotation.updated_at).toISOString(),
      };
      await writeRecord(record);
      if (encoder) {
        annotationBytes += encoder.encode(annotationDocumentEntry(record, index + 1)).byteLength;
        assertOfflineExportSize(0, annotationBytes);
      }
      annotationRecords?.push(record);
    }
  }
  if (options.includeNotebook && notebook) {
    const annotationIds = new Set(includedAnnotations.map(annotation => annotation.id));
    const blocks = notebook.blocks.filter(block => block.type === "markdown"
      || (block.type === "annotation_reference" && block.annotation_id && annotationIds.has(block.annotation_id)));
    await writeRecord({
      record_type: "notebook",
      id: notebook.id,
      title: notebook.title,
      content_markdown: blocks.filter((block) => block.type === "markdown").map((block) => block.markdown ?? "").join("\n\n"),
      blocks,
    });
  }
  const versionIds = new Set(messages.map((message) => message.current_version?.id).filter(Boolean));
  for (const attachment of attachments) {
    const path = objectPaths.get(attachment.id);
    const digest = typeof attachment.sha256 === "string" && /^[a-f0-9]{64}$/i.test(attachment.sha256) ? attachment.sha256 : null;
    await writeRecord({
      record_type: "attachment",
      id: attachment.id,
      conversation_id: attachment.conversation_id,
      original_filename: attachment.original_filename,
      display_name: attachment.display_name,
      declared_mime_type: attachment.declared_mime_type,
      detected_mime_type: attachment.detected_mime_type,
      status: attachment.status ?? "available",
      scan_status: attachment.scan_status ?? "unscanned",
      source_type: attachment.source_type ?? "offline_package",
      source_attachment_id: attachment.source_attachment_id ?? null,
      source: { source_type: attachment.source_type ?? "offline_package", source_attachment_id: attachment.source_attachment_id ?? null },
      metadata: {},
      resolution_status: path ? "available" : options.includeAttachments ? "missing" : "not_included",
      asset_object: { sha256: attachment.sha256, byte_size: attachment.byte_size, detected_mime_type: attachment.detected_mime_type, detected_extension: null },
      ...(options.format === "context" || options.includeAttachments ? {
        object: digest ? { path: path ?? `assets/objects/${digest.slice(0, 2)}/${digest}`, sha256: digest, byte_size: attachment.byte_size } : null,
      } : {}),
    });
  }
  for (const attachment of attachments) {
    for (const occurrence of attachment.occurrences ?? []) {
      if (!versionIds.has(occurrence.message_version_id)) continue;
      await writeRecord({ record_type: "attachment_ref", attachment_id: attachment.id, ...occurrence });
    }
  }
  await writeRecord({ record_type: "end", record_count: recordCount + 1, message_count: messages.length });
}

async function writeMarkdown(
  sink: ByteSink,
  conversation: OfflineConversationRecord,
  messages: MessageListItem[],
  annotations: AnnotationRead[],
  notebook: NotebookRead | undefined,
  attachments: OfflineAttachmentRecord[],
  options: OfflineExportOptions,
  exportedAt: string,
  objectPaths: Map<string, string>,
): Promise<void> {
  let hasOutput = false;
  let pendingEmptyLines = 0;
  const writeLine = async (line: string): Promise<void> => {
    if (!line) {
      pendingEmptyLines += 1;
      return;
    }
    if (hasOutput) await pushText(sink, "\n".repeat(pendingEmptyLines + 1));
    await pushText(sink, line);
    hasOutput = true;
    pendingEmptyLines = 0;
  };
  const finish = async (): Promise<void> => {
    if (hasOutput) await pushText(sink, "\n");
  };
  for (const line of [
    "---",
    `format: ${JSON.stringify("chat-reader-markdown-export")}`,
    "version: 2",
    `conversation_id: ${JSON.stringify(conversation.id)}`,
    `title: ${JSON.stringify(conversation.display_title)}`,
    `message_count: ${messages.length}`,
    `source_profile: ${JSON.stringify(conversation.source_profile)}`,
    `exported_at: ${JSON.stringify(exportedAt)}`,
    "content_scope: current_versions",
    "---",
    "",
    `# ${conversation.display_title}`,
    "",
  ]) await writeLine(line);
  const names = new Map(attachments.map((attachment) => [attachment.id, attachment.display_name]));
  const rewrite = (value: string) => options.includeAttachments ? rewriteMarkdownAttachments(value, names, objectPaths) : value;
  if (options.includeDescription && conversation.description_markdown) {
    for (const line of ["## Description", "", rewrite(conversation.description_markdown.trim()), ""]) await writeLine(line);
  }
  for (const message of messages) {
    const content = message.current_version?.display_text ?? message.current_version?.plain_text ?? message.content_preview ?? "";
    for (const line of ["<!-- chat-reader-message", `id: ${JSON.stringify(message.id)}`, `role: ${JSON.stringify(message.role)}`, `order_key: ${JSON.stringify(message.order_key)}`, `created_at: ${JSON.stringify(message.created_at ?? null)}`, "-->", "", `## ${titleCase(message.role)} · ${message.order_key}`, "", rewrite(content), "", "<!-- /chat-reader-message -->", ""]) {
      await writeLine(line);
    }
  }
  if (options.includeAnnotations && annotations.length) {
    for (const line of ["## Annotations", ""]) await writeLine(line);
    for (const annotation of annotations.filter((item) => !item.is_deleted)) {
      for (const line of [`### ${titleCase(annotation.annotation_type.replaceAll("_", " "))} · ${annotation.id}`, ""]) await writeLine(line);
      if (annotation.quote) {
        const quote = rewrite(annotation.quote);
        for (const line of [...quote.split("\n").map((value) => `> ${value}`), ""]) await writeLine(line);
      }
      if (annotation.comment_markdown) for (const line of [rewrite(annotation.comment_markdown), ""]) await writeLine(line);
    }
  }
  if (options.includeNotebook && notebook) {
    for (const line of ["## Curated Notes", ""]) await writeLine(line);
    if (notebook.title) { await writeLine(`### ${notebook.title}`); await writeLine(""); }
    for (const block of notebook.blocks.filter((item) => item.type === "markdown" && item.markdown)) {
      await writeLine(rewrite(block.markdown!));
      await writeLine("");
    }
  }
  await finish();
}

function rewriteMarkdownAttachments(source: string, names: Map<string, string>, paths: Map<string, string>): string {
  return source.replace(/(!?)\[([^\]]*)\]\(cr-asset:\/\/([0-9a-fA-F-]{36})(?:\s+[^)]*)?\)/g, (_match, image: string, label: string, id: string) => {
    const path = paths.get(id);
    if (!path) return `${image ? "Image" : "Attachment"}: ${names.get(id) ?? label ?? "unknown attachment"} (file not included in this export)`;
    return `${image}[${label || names.get(id) || "attachment"}](${path})`;
  });
}

function safeFilename(value: string): string {
  const normalized = value.replace(/[\\/:*?"<>|\0]/g, "-").replace(/\s+/g, " ").trim().replace(/^[ .-]+|[ .-]+$/g, "").slice(0, 120);
  return normalized || "conversation";
}

function titleCase(value: string): string {
  return value.replace(/\b\w/g, (character) => character.toUpperCase());
}
