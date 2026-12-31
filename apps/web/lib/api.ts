import { authenticationGeneration, notifyAuthenticationFailure, AUTH_GENERATION_CHANGED_EVENT } from "./offline-access";
import { observeSessionResponse, serverSession } from "./server-session";
import { archiveRequestSignal } from "./archive-task-state";
import { withRequestDeadline } from "./request-deadline";
import { IMPORT_PART_BYTES, uploadImportParts } from "./import-parts";
import { sendUpload, type UploadProgress } from "./upload-transport";
import type {AppendSelection} from "./append-selection";
import type {
  ArchivePreferenceDecision,
  CommitImportResponse,
  CleanupApplyResult,
  CleanupOccurrenceRead,
  CleanupRuleRead,
  CleanupScanRead,
  BackgroundTaskRead,
  AnnotationCreateInput,
  AnnotationInboxResponse,
  AnnotationRead,
  AnnotationSyncOperation,
  AnnotationSyncResponse,
  AnnotationUpdateInput,
  AttachmentRead,
  AttachmentListRead,
  AttachmentDirectoryResponse,
  AttachmentUploadItemRead,
  AttachmentUploadSessionRead,
  CapabilitiesRead,
  ConversationEventListResponse,
  ConversationDetail,
  ConversationListItem,
  DuplicateReviewResponse,
  ConversationManagementResponse,
  ConversationCreateInput,
  ConversationCreateResponse,
  ConversationPlacementInput,
  ConversationPlacementResponse,
  ConversationUpdateInput,
  ConversationSortMode,
  DialogueIndexResponse,
  LocatorTargetRequest,
  ConversationTransformResponse,
  ConversationSplitWorkspaceInput,
  ConversationSplitWorkspacePreview,
  ConversationSplitWorkspaceResponse,
  HealthResponse,
  ImportDuplicatePolicy,
  ImportPreviewResponse,
  ImportStatusResponse,
  AdaptiveImportSession,
  AdaptiveMappingPreview,
  ImportFormatHealth,
  ImportFormatProfile,
  ImportFormatRevision,
  AdaptiveArchiveCatalog,
  NotebookRead,
  MessageEditResponse,
  MessageDeleteResponse,
  MessageInsertInput,
  MessageInsertResponse,
  MessageListItem,
  MessageMergeResponse,
  MessageSplitResponse,
  MessageVersionHistoryResponse,
  MessageVersionDeleteResponse,
  MessageWindowResponse,
  ReaderTurnResponse,
  ResolvedLocatorResponse,
  ProjectConversationRead,
  ProjectCreate,
  ProjectRead,
  ProjectPlacementInput,
  ProjectUpdate,
  ProjectSortMode,
  ReadingPositionResponse,
  ReadingContentBaselineResponse,
  ReadingContentChangesResponse,
  RecentItemInput,
  RecentItemRead,
  RenderBlockRead,
  SearchReindexResponse,
  SearchResponse,
  OfflineCatalogResponse,
  OfflinePackageQueued,
  ShareCreateInput,
  ShareCreateResponse,
  ShareRead,
  SharePreviewResponse,
  OwnedSharePage,
  ShareBatchResult,
  ShareUpdateInput,
  SharedConversationBootstrap,
  TocResponse,
  TocRefreshInput,
  UserPreferenceRead,
  UserPreferenceUpdate,
  UserFeatureCollection,
  UserFeatureEntry,
  ConversationTagValue,
  SortDirection,
  SkillCategory,
  SkillLocale,
  SkillRead,
  SkillDetail,
  SkillResolve,
} from "./types";

// Browser requests stay on the current Next.js origin. next.config.mjs proxies
// /api/* to FastAPI over the server-side API_INTERNAL_URL.
export const API_BASE_URL = "";

export class ApiRequestError extends Error {
  readonly status: number;
  readonly path: string;
  readonly code?: string;
  readonly details?: Record<string, unknown>;

  constructor(message: string, status: number, path: string, code?: string, details?: Record<string, unknown>) {
    super(message);
    this.name = "ApiRequestError";
    this.status = status;
    this.path = path;
    this.code = code;
    this.details = details;
  }
}

export async function getHealth(): Promise<HealthResponse> {
  return fetchJson<HealthResponse>("/api/health");
}

export async function getCapabilities(): Promise<CapabilitiesRead> {
  return withRequestDeadline(signal => fetchJson<CapabilitiesRead>("/api/capabilities", { signal }));
}

export async function getAttachment(attachmentId: string, shareToken?: string, adminUserId?: string, signal?: AbortSignal): Promise<AttachmentRead> {
  const path = adminUserId ? `/api/admin/content/users/${encodeURIComponent(adminUserId)}/attachments/${attachmentId}` : shareToken
    ? `/api/shared/${encodeURIComponent(shareToken)}/attachments/${attachmentId}`
    : `/api/attachments/${attachmentId}`;
  return fetchJson<AttachmentRead>(path, { signal });
}

export async function getConversationAttachments(conversationId: string): Promise<AttachmentRead[]> {
  return (await withRequestDeadline(signal => fetchJson<AttachmentListRead>(`/api/conversations/${conversationId}/attachments`, { signal }))).items;
}

export async function getAttachmentDirectory(
  input: {
    q?: string;
    mimeType?: string;
    used?: "all" | "used" | "unused";
    projectId?: string;
    limit?: number;
    offset?: number;
    signal?: AbortSignal;
  } = {},
): Promise<AttachmentDirectoryResponse> {
  const params = new URLSearchParams();
  if (input.q?.trim()) params.set("q", input.q.trim());
  if (input.mimeType?.trim()) params.set("mime_type", input.mimeType.trim());
  if (input.used) params.set("used", input.used);
  if (input.projectId) params.set("project_id", input.projectId);
  params.set("limit", String(input.limit ?? 50));
  params.set("offset", String(input.offset ?? 0));
  return fetchJson<AttachmentDirectoryResponse>(`/api/attachments/directory?${params.toString()}`, { signal: input.signal });
}

export async function createAttachmentUploadSession(
  conversationId: string,
  input: { targetMessageId?: string; baseMessageVersionId?: string; requestId?: string } = {},
): Promise<AttachmentUploadSessionRead> {
  return withRequestDeadline(signal => fetchJson<AttachmentUploadSessionRead>(
    `/api/conversations/${conversationId}/attachment-upload-sessions`,
    { ...jsonRequest("POST", {
      target_message_id: input.targetMessageId,
      base_message_version_id: input.baseMessageVersionId,
      request_id: input.requestId,
    }), signal },
  ));
}

export async function getAttachmentUploadSession(sessionId: string): Promise<AttachmentUploadSessionRead> {
  return withRequestDeadline(signal => fetchJson<AttachmentUploadSessionRead>(`/api/attachment-upload-sessions/${sessionId}`, { signal }));
}

export function uploadWriteIssue(error: unknown) {
  if (!(error instanceof ApiRequestError)) return undefined;
  if (error.status === 507) return "storage_full";
  if (error.status === 503 && error.code === "UPLOAD_WRITE_INCOMPLETE") return "incomplete_write";
  return undefined;
}

/** Only these item-route rejections precede staging. A generic 429, a
 * missing response or a failure while finalizing still needs a receipt. */
export function isAttachmentStagingBusy(error: unknown, sessionId?: string) {
  return !!sessionId && error instanceof ApiRequestError && error.status === 429
    && error.path.split("?")[0] === `/api/attachment-upload-sessions/${sessionId}/items`
    && (error.code === "UPLOAD_STAGING_BUSY" || error.code === "UPLOAD_QUEUE_FULL");
}

export function uploadAttachmentItem(
  sessionId: string,
  file: File,
  onProgress?: (progress: number) => void,
  requestId?: string,
): { promise: Promise<AttachmentUploadItemRead>; cancel: () => void } {
  const requestGeneration = authenticationGeneration();
  const controller = new AbortController();
  const body = new FormData();
  body.append("file", file, file.name);
  const path = `/api/attachment-upload-sessions/${sessionId}/items${requestId ? `?request_id=${encodeURIComponent(requestId)}` : ""}`;
  const promise = sendUpload(path, body, { headers: {}, signal: controller.signal,
    onProgress: progress => { if (requestGeneration === authenticationGeneration()) onProgress?.(progress.percent ?? 0); },
  }).then(async response => {
    if (requestGeneration !== authenticationGeneration()) throw new Error("Account changed");
    if (response.status === 401) notifyAuthenticationFailure(requestGeneration, response.headers.get("X-Chat-Reader-Auth-Reason"));
    if (!response.ok) throw await getApiRequestError(response, path);
    return response.json() as Promise<AttachmentUploadItemRead>;
  });
  return { promise, cancel: () => controller.abort() };
}

export async function finalizeConversationAttachments(conversationId: string, uploadItemIds: string[], imageLaneWidth?: number): Promise<AttachmentRead[]> {
  return (await withRequestDeadline(signal => fetchJson<AttachmentListRead>(
    `/api/conversations/${conversationId}/attachments`,
    { ...jsonRequest("POST", { upload_item_ids: uploadItemIds, ...(imageLaneWidth === undefined ? {} : { image_lane_width: imageLaneWidth }) }), signal },
  ))).items;
}

export async function deleteAttachmentUploadItem(sessionId: string, itemId: string): Promise<void> {
  await withRequestDeadline(signal => fetchJson<void>(`/api/attachment-upload-sessions/${sessionId}/items/${itemId}`, { method: "DELETE", signal }), undefined, 20_000);
}

export async function updateConversationAttachment(conversationId: string, attachmentId: string, displayName: string): Promise<AttachmentRead> {
  return withRequestDeadline(signal => fetchJson<AttachmentRead>(
    `/api/conversations/${conversationId}/attachments/${attachmentId}`,
    { ...jsonRequest("PATCH", { display_name: displayName }), signal },
  ));
}

export async function deleteConversationAttachment(conversationId: string, attachmentId: string): Promise<void> {
  await withRequestDeadline(signal => fetchJson<void>(`/api/conversations/${conversationId}/attachments/${attachmentId}`, { method: "DELETE", signal }), undefined, 20_000);
}

export async function getPreferences(signal?: AbortSignal): Promise<UserPreferenceRead> {
  return fetchJson<UserPreferenceRead>("/api/preferences", { signal });
}

export async function resolveArchivePreferenceAdoption(
  adoptionId: string,
  decision: ArchivePreferenceDecision,
): Promise<UserPreferenceRead> {
  return fetchJson<UserPreferenceRead>(
    `/api/preferences/archive-adoptions/${encodeURIComponent(adoptionId)}`,
    jsonRequest("POST", { decision }),
  );
}

export async function updatePreferences(input: UserPreferenceUpdate): Promise<UserPreferenceRead> {
  return fetchJson<UserPreferenceRead>("/api/preferences", jsonRequest("PATCH", input));
}

export async function getUserFeatureEntries<T>(
  collection: UserFeatureCollection,
  signal?: AbortSignal,
): Promise<UserFeatureEntry<T>[]> {
  return fetchJson<UserFeatureEntry<T>[]>(`/api/user-feature-entries/${collection}`, { signal });
}

export async function saveUserFeatureEntry<T>(
  collection: UserFeatureCollection,
  id: string,
  input: { expected_revision: number; value: T },
): Promise<UserFeatureEntry<T>> {
  return fetchJson<UserFeatureEntry<T>>(
    `/api/user-feature-entries/${collection}/${encodeURIComponent(id)}`,
    jsonRequest("PUT", input),
  );
}

export async function deleteUserFeatureEntry(
  collection: UserFeatureCollection,
  id: string,
  expectedRevision: number,
): Promise<void> {
  await fetchJson<void>(
    `/api/user-feature-entries/${collection}/${encodeURIComponent(id)}?expected_revision=${expectedRevision}`,
    { method: "DELETE" },
  );
}

export function syncPreferenceFields(input: import("./types").PreferenceSyncRequest, signal?: AbortSignal): Promise<import("./types").PreferenceSyncResponse> {
  return fetchJson("/api/preferences/sync", { ...jsonRequest("POST", input), signal });
}

export async function getConversations(
  input: {
    q?: string;
    tagId?: string;
    includeArchived?: boolean;
    statusScope?: "active" | "archived" | "all";
    scope?: "all" | "history" | "unclassified";
    sort?: ConversationSortMode;
    direction?: SortDirection;
    limit?: number;
    offset?: number;
  } = {},
  signal?: AbortSignal,
): Promise<ConversationListItem[]> {
  const params = new URLSearchParams();
  if (input.tagId) params.set("tag_id", input.tagId);
  if (input.q?.trim()) params.set("q", input.q.trim());
  if (input.includeArchived) {
    params.set("include_archived", "true");
  }
  if (input.statusScope) params.set("status_scope", input.statusScope);
  if (input.scope) {
    params.set("scope", input.scope);
  }
  if (input.sort) params.set("sort", input.sort);
  if (input.direction) params.set("direction", input.direction);
  if (input.limit) params.set("limit", String(input.limit));
  if (input.offset !== undefined) params.set("offset", String(input.offset));
  const query = params.toString();
  return fetchJson<ConversationListItem[]>(`/api/conversations${query ? `?${query}` : ""}`, { signal });
}

export async function getDuplicateReviews(
  input: {
    statusScope?: "active" | "archived" | "all";
    limit?: number;
    offset?: number;
    signal?: AbortSignal;
  } = {},
): Promise<DuplicateReviewResponse> {
  const params = new URLSearchParams();
  if (input.statusScope) params.set("status_scope", input.statusScope);
  params.set("limit", String(input.limit ?? 25));
  params.set("offset", String(input.offset ?? 0));
  return fetchJson<DuplicateReviewResponse>(`/api/conversations/duplicates?${params.toString()}`, { signal: input.signal });
}

export async function createConversation(input: ConversationCreateInput): Promise<ConversationCreateResponse> {
  return fetchJson<ConversationCreateResponse>("/api/conversations", jsonRequest("POST", input));
}

export async function insertConversationMessages(
  conversationId: string,
  input: MessageInsertInput,
): Promise<MessageInsertResponse> {
  return fetchJson<MessageInsertResponse>(
    `/api/conversations/${conversationId}/messages/insert`,
    jsonRequest("POST", input),
  );
}

export async function deleteMessage(messageId: string, expectedOfflineRevision?: number): Promise<MessageDeleteResponse> {
  const suffix = expectedOfflineRevision === undefined ? "" : `?expected_offline_revision=${expectedOfflineRevision}`;
  return fetchJson<MessageDeleteResponse>(`/api/messages/${messageId}${suffix}`, { method: "DELETE" });
}

export async function restoreDeletedMessage(messageId: string, expectedOfflineRevision?: number): Promise<MessageDeleteResponse> {
  const suffix = expectedOfflineRevision === undefined ? "" : `?expected_offline_revision=${expectedOfflineRevision}`;
  return fetchJson<MessageDeleteResponse>(`/api/messages/${messageId}/restore${suffix}`, jsonRequest("POST", {}));
}

export async function getConversation(conversationId: string, signal?: AbortSignal): Promise<ConversationDetail> {
  return fetchJson<ConversationDetail>(`/api/conversations/${conversationId}`, { signal });
}

export async function updateConversation(
  conversationId: string,
  input: ConversationUpdateInput,
  signal?: AbortSignal,
): Promise<ConversationManagementResponse> {
  return fetchJson<ConversationManagementResponse>(
    `/api/conversations/${conversationId}`,
    { ...jsonRequest("PATCH", input), signal },
  );
}

export type MessageMarkdownCopyPlan = {
  version_id: string;
  markdown: string;
  attachments: {
    id: string; mime_type: string | null; source_sha256: string | null;
    content_url: string; available: boolean;
  }[];
};

export function getMessageMarkdownCopyPlan(messageId: string, signal?: AbortSignal) {
  return fetchJson<MessageMarkdownCopyPlan>(`/api/messages/${encodeURIComponent(messageId)}/markdown-copy`, { signal });
}

export function publishMessageCopyImages(messageId: string, versionId: string, attachmentIds: string[], signal?: AbortSignal) {
  return fetchJson<{ urls: Record<string, string> }>(`/api/messages/${encodeURIComponent(messageId)}/markdown-copy`, {
    ...jsonRequest("POST", { base_version_id: versionId, attachment_ids: attachmentIds }), signal,
  });
}

export function uploadMessageCopyPreview(attachmentId: string, sourceHash: string, png: Blob, signal?: AbortSignal) {
  return fetchJson<void>(`/api/attachments/${encodeURIComponent(attachmentId)}/markdown-copy-preview?source_sha256=${encodeURIComponent(sourceHash)}`, {
    method: "PUT", body: png, headers: { "Content-Type": "image/png" }, signal,
  });
}

export async function getConversationAnnotations(conversationId: string, includeDeleted = false): Promise<AnnotationRead[]> {
  return fetchJson<AnnotationRead[]>(`/api/conversations/${conversationId}/annotations${includeDeleted ? "?include_deleted=true" : ""}`);
}

export async function getAnnotationInbox(
  options: {
    anchorStatus?: AnnotationRead["anchor_status"];
    limit?: number;
    offset?: number;
    signal?: AbortSignal;
  } = {},
): Promise<AnnotationInboxResponse> {
  const params = new URLSearchParams();
  if (options.anchorStatus) params.set("anchor_status", options.anchorStatus);
  params.set("limit", String(options.limit ?? 50));
  params.set("offset", String(options.offset ?? 0));
  return fetchJson<AnnotationInboxResponse>(`/api/annotations/inbox?${params.toString()}`, { signal: options.signal });
}

export async function getReadingListSummary(params: URLSearchParams, signal?: AbortSignal) {
  const generation = authenticationGeneration();
  const result = await fetchJson<import("./types").ReadingListSummaryResponse>(`/api/reading-list?${params}`, { signal });
  if (generation !== authenticationGeneration()) throw new Error("Account changed");
  return result;
}

export async function getAnnotationInboxSummary(params: URLSearchParams, signal?: AbortSignal) {
  const generation = authenticationGeneration();
  const result = await fetchJson<import("./types").AnnotationInboxSummaryResponse>(`/api/annotations/inbox/summary?${params}`, { signal });
  if (generation !== authenticationGeneration()) throw new Error("Account changed");
  return result;
}

export async function createConversationAnnotation(conversationId: string, input: AnnotationCreateInput): Promise<AnnotationRead> {
  return fetchJson<AnnotationRead>(`/api/conversations/${conversationId}/annotations`, jsonRequest("POST", input));
}

export async function updateConversationAnnotation(annotationId: string, input: AnnotationUpdateInput): Promise<AnnotationRead> {
  return fetchJson<AnnotationRead>(`/api/annotations/${annotationId}`, jsonRequest("PATCH", input));
}

export async function deleteConversationAnnotation(annotationId: string, baseRevision: number): Promise<void> {
  await fetchJson<void>(`/api/annotations/${annotationId}?base_revision=${baseRevision}`, { method: "DELETE" });
}

export async function syncConversationAnnotations(operations: AnnotationSyncOperation[]): Promise<AnnotationSyncResponse> {
  return fetchJson<AnnotationSyncResponse>("/api/annotations/sync", jsonRequest("POST", { operations }));
}

export async function getConversationNotebook(conversationId: string): Promise<NotebookRead> {
  return fetchJson<NotebookRead>(`/api/conversations/${conversationId}/notebook`);
}

export async function getConversationNotebookConflicts(conversationId: string): Promise<NotebookRead[]> {
  return fetchJson<NotebookRead[]>(`/api/conversations/${conversationId}/notebook/conflicts`);
}

export async function updateConversationNotebook(
  conversationId: string,
  input: Pick<NotebookRead, "title" | "blocks"> & { id?: string; base_revision: number },
): Promise<NotebookRead> {
  return fetchJson<NotebookRead>(`/api/conversations/${conversationId}/notebook`, jsonRequest("PUT", input));
}

export async function getOfflineCatalog(): Promise<OfflineCatalogResponse> {
  const generation = authenticationGeneration();
  const read = async () => {
    const catalog = await fetchJson<OfflineCatalogResponse>("/api/offline/catalog");
    if (generation !== authenticationGeneration()) throw new Error("Account changed");
    return catalog;
  };
  try {
    return await read();
  } catch (error) {
    const transient = error instanceof ApiRequestError
      ? [500, 502, 503, 504].includes(error.status)
      : error instanceof Error && error.message === "CONNECTION_FAILED";
    if (!transient || generation !== authenticationGeneration()) throw error;
    // The same-origin proxy can lose a reused connection before this read
    // reaches the API. Retry only this read, once; never package admission.
    await new Promise<void>(resolve => setTimeout(resolve, 250));
    if (generation !== authenticationGeneration()) throw error;
    return read();
  }
}

export async function queueOfflinePackage(
  input: {
    scope: "conversation" | "project" | "all";
    conversation_id?: string;
    project_id?: string;
    known_revisions?: Record<string, number>;
    change_base?: import("./offline-changes").OfflineChangeBase;
    include_assets?: "none" | "small" | "all";
  },
  idempotencyKey?: string,
  signal?: AbortSignal,
): Promise<OfflinePackageQueued> {
  const request = jsonRequest("POST", input);
  return fetchJson<OfflinePackageQueued>("/api/offline/packages", { ...request, signal, headers: { ...request.headers, ...(idempotencyKey ? { "Idempotency-Key": idempotencyKey } : {}) } });
}

export function getOfflinePackageDownloadUrl(packageId: string): string {
  return `${API_BASE_URL}/api/offline/packages/${packageId}/download`;
}

export async function deleteConversation(conversationId: string): Promise<void> {
  await fetchJson<void>(`/api/conversations/${conversationId}`, { method: "DELETE" });
}

export async function getSkills(input: { category?: SkillCategory; locale?: SkillLocale } = {}, signal?: AbortSignal): Promise<SkillRead[]> {
  const params = new URLSearchParams();
  if (input.category) params.set("category", input.category);
  if (input.locale) params.set("locale", input.locale);
  const query = params.toString();
  return fetchJson<SkillRead[]>(`/api/skills${query ? `?${query}` : ""}`, { signal: skillRequestSignal(signal) });
}

export async function getSkill(skillId: string, signal?: AbortSignal): Promise<SkillDetail> {
  return fetchJson<SkillDetail>(`/api/skills/${skillId}`, { signal: skillRequestSignal(signal) });
}

export async function getSkillContent(skillId: string): Promise<string> {
  const response = await fetch(`/api/skills/${skillId}/content`, { credentials: "include" });
  if (!response.ok) throw new ApiRequestError(`Skill content request failed (${response.status}).`, response.status, `/api/skills/${skillId}/content`);
  return response.text();
}

export async function createSkill(input: { category: SkillCategory; locale?: SkillLocale; name: string; file: File }): Promise<SkillRead> {
  const body = new FormData();
  body.append("category", input.category); if (input.locale) body.append("locale", input.locale); body.append("name", input.name); body.append("file", input.file, input.file.name);
  return fetchJson<SkillRead>("/api/skills", { method: "POST", body });
}

export async function updateSkill(skillId: string, input: { name?: string; status?: "ACTIVE" | "DISABLED" }): Promise<SkillRead> {
  return fetchJson<SkillRead>(`/api/skills/${skillId}`, jsonRequest("PATCH", input));
}

export type SkillBundleRevision = { revision: number; digest: string; source_kind: string; byte_size: number; created_at: string; is_current: boolean };
export type SkillBundleMember = { path: string; sha256: string; byte_size: number };

export function getSkillRevisions(skillId: string, offset = 0, system = false, signal?: AbortSignal): Promise<SkillBundleRevision[]> {
  return fetchJson(`${system ? "/api/admin/system-skills" : "/api/skills"}/${skillId}/revisions?offset=${offset}&limit=50`, { signal: skillRequestSignal(signal) });
}

export function getSkillMembers(skillId: string, revision: number, system = false): Promise<SkillBundleMember[]> {
  return fetchJson(`${system ? "/api/admin/system-skills" : "/api/skills"}/${skillId}/revisions/${revision}/members`);
}

export async function replaceSkillBundle(skillId: string, baseRevision: number, file: File, system = false): Promise<SkillRead | import("./admin-client").SystemSkill> {
  const body = new FormData();
  body.append("base_revision", String(baseRevision)); body.append("file", file, file.name);
  return fetchJson(`${system ? "/api/admin/system-skills" : "/api/skills"}/${skillId}/revisions`, { method: "POST", body, signal: AbortSignal.timeout(60_000) });
}

export type ImageDisplayRead = {
  source_sha256: string; scale_percent: number;
  original_width: number; original_height: number; width: number; height: number;
  configured?: boolean;
};

export function getImageDisplay(id: string, signal?: AbortSignal) {
  return fetchJson<ImageDisplayRead>(`/api/attachments/${encodeURIComponent(id)}/image-display`, { signal, cache: "no-store" });
}

export function setImageDisplay(id: string, before: ImageDisplayRead, percent: number, signal?: AbortSignal) {
  return fetchJson<ImageDisplayRead>(`/api/attachments/${encodeURIComponent(id)}/image-display`, {
    ...jsonRequest("PUT", { source_sha256: before.source_sha256, expected_scale_percent: before.scale_percent, scale_percent: percent }), signal,
  });
}

function skillRequestSignal(signal?: AbortSignal): AbortSignal {
  return signal ? AbortSignal.any([signal, AbortSignal.timeout(20_000)]) : AbortSignal.timeout(20_000);
}

export async function deleteSkill(skillId: string): Promise<void> {
  await fetchJson<void>(`/api/skills/${skillId}`, { method: "DELETE" });
}

export async function setSkillSelection(input: { category: SkillCategory; locale?: SkillLocale; skill_id: string | null }): Promise<void> {
  await fetchJson<void>("/api/skills/selections", jsonRequest("PUT", input));
}

export async function resolveSkill(category: SkillCategory, locale: SkillLocale): Promise<SkillResolve> {
  return fetchJson<SkillResolve>(`/api/skills/resolve?category=${encodeURIComponent(category)}&locale=${encodeURIComponent(locale)}`);
}

export async function queueConversationBatchDelete(
  conversationIds: string[],
  idempotencyKey = `conversation-delete-${crypto.randomUUID()}`,
  signal?: AbortSignal,
): Promise<BackgroundTaskRead> {
  const request = jsonRequest("POST", { conversation_ids: conversationIds });
  return fetchJson<BackgroundTaskRead>("/api/conversations/batch-delete", {
    ...request,
    signal: archiveRequestSignal(signal),
    headers: {
      ...request.headers,
      "Idempotency-Key": idempotencyKey,
    },
  });
}

export async function archiveConversation(conversationId: string): Promise<ConversationManagementResponse> {
  return fetchJson<ConversationManagementResponse>(`/api/conversations/${conversationId}/archive`, { method: "POST" });
}

export async function unarchiveConversation(conversationId: string): Promise<ConversationManagementResponse> {
  return fetchJson<ConversationManagementResponse>(`/api/conversations/${conversationId}/unarchive`, { method: "POST" });
}

export async function getConversationMessages(
  conversationId: string,
  options: { includeBlocks?: boolean; limit?: number; offset?: number; signal?: AbortSignal } = {},
): Promise<MessageListItem[]> {
  const params = new URLSearchParams({
    include_blocks: String(options.includeBlocks ?? true),
    limit: String(options.limit ?? 200),
    offset: String(options.offset ?? 0),
  });

  return fetchJson<MessageListItem[]>(
    `/api/conversations/${conversationId}/messages?${params.toString()}`,
    { signal: options.signal },
  );
}

export async function getConversationMessageWindow(
  conversationId: string,
  options: {
    includeBlocks?: boolean;
    limit?: number;
    offset?: number;
    anchorMessageId?: string;
    anchorOrderKey?: string;
    anchorBefore?: number;
    contentMode?: "full" | "preview";
  } = {},
): Promise<MessageWindowResponse> {
  const params = new URLSearchParams({
    include_blocks: String(options.includeBlocks ?? true),
    limit: String(options.limit ?? 50),
    offset: String(options.offset ?? 0),
  });
  if (options.anchorMessageId) {
    params.set("anchor_message_id", options.anchorMessageId);
  }
  if (options.anchorOrderKey) {
    params.set("anchor_order_key", options.anchorOrderKey);
  }
  if (options.anchorBefore !== undefined) {
    params.set("anchor_before", String(options.anchorBefore));
  }
  if (options.contentMode) {
    params.set("content_mode", options.contentMode);
  }

  return fetchJson<MessageWindowResponse>(
    `/api/conversations/${conversationId}/message-window?${params.toString()}`,
  );
}

export async function getConversationReaderTurn(
  conversationId: string,
  anchorMessageId?: string,
  signal?: AbortSignal,
): Promise<ReaderTurnResponse> {
  const params = new URLSearchParams();
  if (anchorMessageId) params.set("anchor_message_id", anchorMessageId);
  const suffix = params.toString() ? `?${params.toString()}` : "";
  return fetchJson<ReaderTurnResponse>(`/api/conversations/${conversationId}/reader-turn${suffix}`, { signal });
}

export async function resolveConversationLocator(
  conversationId: string,
  input: LocatorTargetRequest,
  signal?: AbortSignal,
): Promise<ResolvedLocatorResponse> {
  return fetchJson<ResolvedLocatorResponse>(
    `/api/conversations/${conversationId}/resolve-locator`,
    { ...jsonRequest("POST", input), signal },
  );
}

export async function getConversationDialogueIndex(
  conversationId: string,
  options: { offset?: number; limit?: number; anchorMessageId?: string; signal?: AbortSignal } = {},
): Promise<DialogueIndexResponse> {
  const params = new URLSearchParams({
    offset: String(options.offset ?? 0),
    limit: String(options.limit ?? 80),
  });
  if (options.anchorMessageId) params.set("anchor_message_id", options.anchorMessageId);
  return fetchJson<DialogueIndexResponse>(
    `/api/conversations/${conversationId}/dialogue-index?${params.toString()}`,
    { signal: options.signal },
  );
}

export async function queueTocRefresh(
  conversationId: string,
  input: TocRefreshInput,
): Promise<BackgroundTaskRead> {
  return fetchJson<BackgroundTaskRead>(`/api/conversations/${conversationId}/toc/refresh`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "Idempotency-Key": `toc-refresh:${conversationId}:${crypto.randomUUID()}`,
    },
    body: JSON.stringify({
      refresh_dialogue_index: input.refreshDialogueIndex,
      refresh_section_toc: input.refreshSectionToc,
      section_scope: input.sectionScope,
    }),
  });
}

export async function getMessageBlocks(
  messageId: string,
  options: { start?: number; limit?: number } = {},
): Promise<RenderBlockRead[]> {
  const params = new URLSearchParams({
    start: String(options.start ?? 0),
    limit: String(options.limit ?? 50),
  });

  return fetchJson<RenderBlockRead[]>(`/api/messages/${messageId}/blocks?${params.toString()}`);
}

export async function splitMessage(
  messageId: string,
  input: { splitOffset: number; editReason?: string },
): Promise<MessageSplitResponse> {
  return fetchJson<MessageSplitResponse>(
    `/api/messages/${messageId}/split`,
    jsonRequest("POST", {
      split_offset: input.splitOffset,
      edit_reason: input.editReason,
    }),
  );
}

export async function mergeMessages(input: {
  messageIds: string[];
  separator?: string;
  editReason?: string;
}): Promise<MessageMergeResponse> {
  return fetchJson<MessageMergeResponse>(
    "/api/messages/merge",
    jsonRequest("POST", {
      message_ids: input.messageIds,
      separator: input.separator ?? "\n\n",
      edit_reason: input.editReason,
    }),
  );
}

type OrganizePreview = { edition: string; groups: number; absorbed: number; protected_boundaries: number; merge_message_limit?: number };

export function previewOrganization(conversationId: string) {
  return fetchJson<OrganizePreview>(`/api/conversations/${conversationId}/organize`, { cache: "no-store" });
}

export function organizeConversation(conversationId: string, edition: string) {
  return fetchJson<OrganizePreview & { replacements: Record<string, string>; conversation_revision: number; survivor_message_id: string | null }>(
    `/api/conversations/${conversationId}/organize`, jsonRequest("POST", { edition }),
  );
}

export async function mergeConversations(input: {
  conversationIds: string[];
  title?: string;
  projectId?: string;
  idempotencyKey?: string;
}, signal?: AbortSignal): Promise<BackgroundTaskRead> {
  return fetchJson<BackgroundTaskRead>(
    "/api/conversations/merge",
    {
      ...jsonRequest("POST", {
        conversation_ids: input.conversationIds,
        title: input.title,
        project_id: input.projectId,
      }),
      headers: {
        "Content-Type": "application/json",
        ...(input.idempotencyKey ? { "Idempotency-Key": input.idempotencyKey } : {}),
      },
      signal: archiveRequestSignal(signal),
    },
  );
}

export function getConversationBatchDeleteRequest(
  requestKey: string, signal?: AbortSignal,
): Promise<{ found: boolean; task: BackgroundTaskRead | null }> {
  return fetchJson(`/api/conversations/batch-delete/requests/${encodeURIComponent(requestKey)}`, {
    signal: archiveRequestSignal(signal),
  });
}

export function getConversationMergeRequest(requestKey: string, signal?: AbortSignal): Promise<{ found: boolean; task: BackgroundTaskRead | null }> {
  return fetchJson(`/api/conversations/merge/requests/${encodeURIComponent(requestKey)}`, { signal: archiveRequestSignal(signal) });
}

export async function splitConversation(
  conversationId: string,
  input: { startMessageId: string; endMessageId?: string; title?: string; projectId?: string },
): Promise<ConversationTransformResponse> {
  return fetchJson<ConversationTransformResponse>(
    `/api/conversations/${conversationId}/split`,
    jsonRequest("POST", {
      start_message_id: input.startMessageId,
      end_message_id: input.endMessageId,
      title: input.title,
      project_id: input.projectId,
    }),
  );
}

export type MessageSaveReceipt = {
  status: "confirmed"; operation_id: string; message_id: string;
  previous_version_id: string | null; current_version_id: string;
  version_number: number; content_hash: string; conversation_revision: number;
  source_content_hash: string;
};
export function getMessageSaveReceipt(messageId: string, operationId: string): Promise<MessageSaveReceipt> {
  return withRequestDeadline(signal => fetchJson(`/api/messages/${messageId}/save-requests/${operationId}`, { signal }));
}
export async function editMessage(
  messageId: string,
  input: {
    contentMarkdown: string;
    editReason?: string;
    baseVersionId?: string;
    baseContentHash?: string;
    operationId?: string;
    saveMode?: "create_version" | "replace_current";
    editorRevision?: number;
    attachmentOccurrences?: Array<Record<string, unknown>>;
    removedAttachmentActions?: Array<{ attachment_id: string; action: "keep_in_conversation" | "detach_from_conversation" }>;
  },
): Promise<MessageEditResponse | MessageSaveReceipt> {
  return withRequestDeadline(signal => fetchJson<MessageEditResponse | MessageSaveReceipt>(
    `/api/messages/${messageId}`,
    { ...jsonRequest("PATCH", {
      content_markdown: input.contentMarkdown,
      edit_reason: input.editReason,
      base_version_id: input.baseVersionId,
      base_content_hash: input.baseContentHash,
      operation_id: input.operationId,
      save_mode: input.saveMode ?? "create_version",
      editor_revision: input.editorRevision,
      attachment_occurrences: input.attachmentOccurrences ?? [],
      removed_attachment_actions: input.removedAttachmentActions ?? [],
    }), signal },
  ));
}

export async function getMessage(messageId: string, signal?: AbortSignal): Promise<MessageListItem> {
  return fetchJson<MessageListItem>(`/api/messages/${messageId}`, { signal: archiveRequestSignal(signal) });
}

export async function toggleMessageTask(
  messageId: string,
  taskKey: string,
  input: { baseVersionId: string; checked: boolean },
): Promise<MessageEditResponse> {
  return fetchJson<MessageEditResponse>(
    `/api/messages/${messageId}/tasks/${encodeURIComponent(taskKey)}/toggle`,
    jsonRequest("POST", {
      base_version_id: input.baseVersionId,
      checked: input.checked,
    }),
  );
}

export async function selectMessageVersion(messageId: string, versionId: string, signal?: AbortSignal): Promise<MessageEditResponse> {
  return fetchJson<MessageEditResponse>(
    `/api/messages/${messageId}/current-version`,
    { ...jsonRequest("PUT", { version_id: versionId }), signal: archiveRequestSignal(signal) },
  );
}

export async function deleteMessageVersion(messageId: string, versionId: string, signal?: AbortSignal): Promise<MessageVersionDeleteResponse> {
  return fetchJson<MessageVersionDeleteResponse>(`/api/messages/${messageId}/versions/${versionId}`, {
    method: "DELETE",
    signal: archiveRequestSignal(signal),
  });
}

function splitWorkspaceBody(input: ConversationSplitWorkspaceInput) {
  return {
    mode: input.mode,
    source_revision: input.sourceRevision,
    start_message_id: input.startMessageId,
    end_message_id: input.endMessageId,
    boundary_message_id: input.boundaryMessageId,
    message_ids: input.messageIds ?? [],
    titles: input.titles ?? [],
    project_id: input.projectId,
  };
}

export async function previewConversationSplit(conversationId: string, input: ConversationSplitWorkspaceInput): Promise<ConversationSplitWorkspacePreview> {
  return fetchJson<ConversationSplitWorkspacePreview>(
    `/api/conversations/${conversationId}/split-workspace/preview`,
    jsonRequest("POST", splitWorkspaceBody(input)),
  );
}

export async function executeConversationSplit(conversationId: string, input: ConversationSplitWorkspaceInput, idempotencyKey?: string): Promise<ConversationSplitWorkspaceResponse | BackgroundTaskRead> {
  const request = jsonRequest("POST", splitWorkspaceBody(input));
  return fetchJson<ConversationSplitWorkspaceResponse | BackgroundTaskRead>(
    `/api/conversations/${conversationId}/split-workspace${idempotencyKey ? "/requests" : ""}`,
    {
      ...request,
      ...(idempotencyKey ? { headers: { ...request.headers, "Idempotency-Key": idempotencyKey, Prefer: "respond-async" } } : {}),
    },
  );
}

export async function getMessageVersions(messageId: string, signal?: AbortSignal): Promise<MessageVersionHistoryResponse> {
  return fetchJson<MessageVersionHistoryResponse>(`/api/messages/${messageId}/versions`, {
    signal: archiveRequestSignal(signal),
  });
}

export async function restoreMessageVersion(
  messageId: string,
  versionId: string,
  input: { editReason?: string } = {},
): Promise<MessageEditResponse> {
  return fetchJson<MessageEditResponse>(
    `/api/messages/${messageId}/versions/${versionId}/restore`,
    jsonRequest("POST", { edit_reason: input.editReason }),
  );
}

export async function previewImport(files: File[]): Promise<ImportPreviewResponse> {
  const formData = new FormData();
  for (const file of files) {
    formData.append("files", file);
  }

  return fetchJson<ImportPreviewResponse>("/api/imports/preview", {
    method: "POST",
    body: formData,
  });
}

export async function getImportPreview(importId: string): Promise<ImportPreviewResponse> {
  return fetchJson<ImportPreviewResponse>(`/api/imports/${importId}/preview`);
}

export async function commitImport(
  importId: string,
  options: {
    duplicatePolicy?: ImportDuplicatePolicy | "copy";
    projectId?: string | null;
    createArchiveProject?: boolean;
    imageLaneWidth?: number;
  } = {},
): Promise<CommitImportResponse> {
  return fetchJson<CommitImportResponse>(`/api/imports/${importId}/commit`, {
    method: "POST",
    signal: AbortSignal.timeout(300_000),
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      duplicate_policy: options.duplicatePolicy ?? "clone",
      project_id: options.projectId ?? null,
      create_archive_project: options.createArchiveProject ?? false,
      ...(options.imageLaneWidth === undefined ? {} : { image_lane_width: options.imageLaneWidth }),
    }),
  });
}

export async function getActiveImports(): Promise<ImportStatusResponse[]> {
  return fetchJson<ImportStatusResponse[]>("/api/imports/active");
}

export async function getImportStatus(importId: string, signal?: AbortSignal): Promise<ImportStatusResponse> {
  const generation = authenticationGeneration();
  return withRequestDeadline(async deadline => {
    const result = await fetchJson<ImportStatusResponse>(`/api/imports/${importId}/status`, { signal: deadline });
    if (generation !== authenticationGeneration()) throw new Error("Account changed");
    if (!result || result.import_id !== importId || typeof result.status !== "string") {
      throw new ApiRequestError("The original import result could not be confirmed.", 409,
        `/api/imports/${importId}/status`, "IMPORT_RESULT_UNCONFIRMED");
    }
    return result;
  }, signal, 10_000);
}

export async function getActiveTasks(signal?: AbortSignal): Promise<BackgroundTaskRead[]> {
  return withRequestDeadline(deadline => fetchJson<BackgroundTaskRead[]>("/api/tasks/active", { signal: deadline }), signal);
}

export async function getTask(jobId: string, signal?: AbortSignal): Promise<BackgroundTaskRead> {
  return withRequestDeadline(deadline => fetchJson<BackgroundTaskRead>(`/api/tasks/${jobId}`, { signal: deadline }), signal);
}

export type ProjectExportScope = { project_id: string; mode: "selected" | "whole"; sort?: ConversationSortMode; direction?: "asc" | "desc"; reviewed?: string };
type ProjectExportDifference = {count:number; titles:string[]};
export type ProjectExportReview = { name: string; archived: boolean; count: number; limit: number; active_ids: string[]; reviewed: string; remaining_reviewed?:string; can_export_original?:boolean;
  changes?: {added:ProjectExportDifference; removed:ProjectExportDifference; order_changed:boolean} };
export function previewProjectExport(scope: ProjectExportScope, signal?: AbortSignal) {
  return withRequestDeadline(s => fetchJson<ProjectExportReview>(`/api/projects/${scope.project_id}/export-preview?sort=${scope.sort ?? "custom"}&direction=${scope.direction ?? "asc"}`, { signal: s }), signal);
}
export function getBatchExportRequest(key: string, signal: AbortSignal) {
  return fetchJson<{ found: boolean; task: BackgroundTaskRead | null }>(`/api/conversations/batch-export/requests/${encodeURIComponent(key.replace(/^batch-export-/, ""))}`, { signal });
}

export type AppendStatus = {id:string;target:string|null;excerpt:boolean;can_create?:boolean;edition:string|null;state:string;status:string;phase:string;progress:number;
  error:string|null;pending_receipt:string|null;submitted_selection?:AppendInput|null;
  failure?:{code:string;stage:string;recovery:"system_support"|"free_storage"|"review_in_reader"|"retry_existing"}|null;
  selection_capabilities?:{ranges:boolean;max_ranges:number;legacy_max_indexes:number};
  result:{target:string;added:number;skipped:number;partial:boolean;created?:boolean}|null;sources:{ordinal:number;title:string;count:number}[]};
export type AppendChoice = {index:number;role:string;text:string;assets:number;turn:number|null;missing:number};
export type AppendInput = ({target:string;new_project_id?:never}|{new_project_id:string;target?:never})&
  {edition:string;volume:number}&AppendSelection;
export type AppendReview = {title:string;new_project_id?:string;project_name?:string|null;tail:{role:string;text:string|null}|null;live_share:boolean;receipt:string;add:number;skip:number;changed:number;missing:number;partial:boolean};
export const appendImportApi = {
  fromConversation:(cid:string,source:string,key:string,signal:AbortSignal)=>
    fetchJson<{id:string}>(`/api/conversations/${encodeURIComponent(cid)}/append-imports/from-conversation`,{
      ...jsonRequest("POST",{source}),headers:{"Content-Type":"application/json","Idempotency-Key":key},signal}),
  stage:(cid:string,files:File[],key:string,signal:AbortSignal) => {
    if (needsImportParts(files)) {
      return createAdaptiveImportSession(files, null, null, { requestId: key, signal, appendTarget: cid })
        .then(session => ({ id: session.import_id }));
    }
    const data = new FormData(); for (const file of files) data.append("files",file);
    return fetchJson<{id:string}>(`/api/conversations/${encodeURIComponent(cid)}/append-imports`,{method:"POST",body:data,headers:{"Idempotency-Key":key},signal});
  },
  status:(id:string,signal?:AbortSignal)=>withRequestDeadline(s=>fetchJson<AppendStatus>(`/api/append-imports/${id}`,{signal:s}),signal),
  choices:(id:string,edition:string,volume:number,page:number,signal:AbortSignal)=>fetchJson<{items:AppendChoice[];page_size:number}>(`/api/append-imports/${id}/choices?edition=${edition}&volume=${volume}&page=${page}`,{signal}),
  targets:(id:string,term:string,page:number,signal:AbortSignal)=>fetchJson<{items:{id:string;title:string;project:string|null}[];more:boolean}>(`/api/append-imports/${id}/targets?q=${encodeURIComponent(term)}&page=${page}`,{signal}),
  review:(id:string,selection:AppendInput,signal:AbortSignal)=>fetchJson<AppendReview>(`/api/append-imports/${id}/review`,{...jsonRequest("POST",selection),signal}),
  confirm:(id:string,selection:AppendInput,receipt:string,checks:{allow_partial:boolean;allow_share:boolean;allow_changed:boolean},signal:AbortSignal)=>
    fetchJson<AppendStatus>(`/api/append-imports/${id}/confirm`,{...jsonRequest("POST",{...selection,receipt,...checks}),signal}),
};
export async function queueConversationBatchExport(conversationIds: string[], idempotencyKey: string, signal: AbortSignal, projectScope?: ProjectExportScope): Promise<BackgroundTaskRead> {
  const request = jsonRequest("POST", { conversation_ids: conversationIds, ...(projectScope ? { project_scope: projectScope } : {}) });
  return fetchJson<BackgroundTaskRead>("/api/conversations/batch-export", {
    ...request, signal, headers: { ...request.headers, "Idempotency-Key": idempotencyKey },
  });
}

export type ExportArtifactStatus = {
  parts?: Array<{ artifact_id: string; filename: string; byte_size: number; sha256: string; part_index: number }>;
  artifact_id: string; status: string; expires_at: string; server_now: string;
  retention_seconds: number | null; release_on_close: boolean; download_url: string | null;
};
export const exportArtifactApi = {
  status: (id: string) => withRequestDeadline(signal => fetchJson<ExportArtifactStatus>(`/api/exports/${id}`, { cache: "no-store", signal })),
  usage: (id: string, sessionId: string) => withRequestDeadline(signal => fetchJson<ExportArtifactStatus>(`/api/exports/${id}/usage`, { ...jsonRequest("POST", { session_id: sessionId }), signal })),
  release: (id: string, sessionId: string) => withRequestDeadline(signal => fetchJson<ExportArtifactStatus>(`/api/exports/${id}/release`, { ...jsonRequest("POST", { session_id: sessionId }), keepalive: true, signal })),
  // Claims expire in 15 seconds. Only bound the receipt, never the file transfer.
  claim: (id: string, sessionId: string) => withRequestDeadline(signal => fetchJson<{ download_url: string }>(`/api/exports/${id}/download-claims`, { ...jsonRequest("POST", { session_id: sessionId }), signal }), undefined, 12_000),
  regenerate: (id: string, key: string) => withRequestDeadline(signal => fetchJson<BackgroundTaskRead>(`/api/exports/${id}/regenerate`, { method: "POST", headers: { "Idempotency-Key": key }, body: "{}", signal })),
};

export async function retryTask(jobId: string, signal?: AbortSignal): Promise<BackgroundTaskRead> {
  return withRequestDeadline(deadline => fetchJson<BackgroundTaskRead>(`/api/tasks/${jobId}/retry`, { method: "POST", signal: deadline }), signal);
}

export async function cancelTask(jobId: string, signal?: AbortSignal, sourceDisposition?: "retain" | "discard"): Promise<BackgroundTaskRead> {
  return withRequestDeadline(deadline => fetchJson<BackgroundTaskRead>(`/api/tasks/${jobId}/cancel`, {
    method: "POST", signal: deadline,
    ...(sourceDisposition ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify({ source_disposition: sourceDisposition }) } : {}),
  }), signal);
}

export async function getProjects(input: {
  includeArchived?: boolean;
  sort?: ProjectSortMode;
  direction?: SortDirection;
} = {}, signal?: AbortSignal): Promise<ProjectRead[]> {
  const params = new URLSearchParams();
  if (input.includeArchived) params.set("include_archived", "true");
  if (input.sort) params.set("sort", input.sort);
  if (input.direction) params.set("direction", input.direction);
  return withRequestDeadline(deadline => fetchJson<ProjectRead[]>(
    `/api/projects${params.size ? `?${params.toString()}` : ""}`, { signal: deadline },
  ), signal);
}

export async function createProject(input: ProjectCreate): Promise<ProjectRead> {
  return withRequestDeadline(signal => fetchJson<ProjectRead>("/api/projects", { ...jsonRequest("POST", input), signal }));
}

export async function updateProject(projectId: string, input: ProjectUpdate): Promise<ProjectRead> {
  return fetchJson<ProjectRead>(`/api/projects/${projectId}`, jsonRequest("PATCH", input));
}

export async function deleteProject(projectId: string): Promise<void> {
  await fetchJson<void>(`/api/projects/${projectId}`, { method: "DELETE" });
}

export async function placeProject(projectId: string, input: ProjectPlacementInput): Promise<ProjectRead> {
  return fetchJson<ProjectRead>(`/api/projects/${projectId}/placement`, jsonRequest("PUT", input));
}

export async function getProjectConversations(
  projectId: string,
  input: { sort?: ConversationSortMode; direction?: SortDirection; limit?: number; offset?: number; signal?: AbortSignal } = {},
): Promise<ProjectConversationRead[]> {
  const params = new URLSearchParams();
  if (input.sort) params.set("sort", input.sort);
  if (input.direction) params.set("direction", input.direction);
  if (input.limit) params.set("limit", String(input.limit));
  if (input.offset !== undefined) params.set("offset", String(input.offset));
  return fetchJson<ProjectConversationRead[]>(
    `/api/projects/${projectId}/conversations${params.size ? `?${params.toString()}` : ""}`,
    { signal: input.signal },
  );
}

export async function updateProjectOrder(projectIds: string[]): Promise<void> {
  await fetchJson<void>("/api/projects/order", jsonRequest("PUT", { project_ids: projectIds }));
}

export async function updateConversationOrder(conversationIds: string[]): Promise<void> {
  await fetchJson<void>("/api/conversations/order", jsonRequest("PUT", { conversation_ids: conversationIds }));
}

export type OrderScope = { scope: "all" | "unclassified" | "project"; project_id?: string };
export function getConversationOrder(input: OrderScope, signal?: AbortSignal): Promise<{ version: string; count: number; initialized: boolean }> {
  return fetchJson(`/api/conversation-order?${new URLSearchParams(input)}`, { signal });
}
export function changeConversationOrder(input: OrderScope & {
  expected_version: string; conversation_id?: string; before_id?: string | null; after_id?: string | null;
  initialize_from?: { mode: ConversationSortMode; direction: SortDirection }; rebuild?: boolean;
}): Promise<{ version: string; count: number; initialized: boolean }> {
  return fetchJson("/api/conversation-order", jsonRequest("PUT", input));
}

export async function updateProjectConversationOrder(projectId: string, conversationIds: string[]): Promise<void> {
  await fetchJson<void>(
    `/api/projects/${projectId}/conversations/order`,
    jsonRequest("PUT", { conversation_ids: conversationIds }),
  );
}

export async function recordRecentProject(projectId: string): Promise<ProjectRead> {
  return fetchJson<ProjectRead>(`/api/projects/${projectId}/recent`, { method: "POST" });
}

export async function addConversationToProject(
  projectId: string,
  conversationId: string,
): Promise<ProjectConversationRead> {
  return fetchJson<ProjectConversationRead>(
    `/api/projects/${projectId}/conversations/${conversationId}`,
    { method: "POST" },
  );
}

export async function removeConversationFromProject(projectId: string, conversationId: string): Promise<void> {
  await fetchJson<void>(`/api/projects/${projectId}/conversations/${conversationId}`, {
    method: "DELETE",
  });
}

export async function addConversationToProjectMembership(
  conversationId: string,
  projectId: string,
): Promise<ConversationManagementResponse> {
  return fetchJson<ConversationManagementResponse>(
    `/api/conversations/${conversationId}/projects/${projectId}`,
    { method: "POST" },
  );
}

export async function removeConversationFromProjectMembership(
  conversationId: string,
  projectId: string,
): Promise<void> {
  await fetchJson<void>(`/api/conversations/${conversationId}/projects/${projectId}`, {
    method: "DELETE",
  });
}

export async function moveConversationToProject(
  conversationId: string,
  projectId: string | null,
): Promise<ConversationManagementResponse> {
  return fetchJson<ConversationManagementResponse>(
    `/api/conversations/${conversationId}/project`,
    jsonRequest("PUT", { project_id: projectId }),
  );
}

export async function placeConversation(
  conversationId: string,
  input: ConversationPlacementInput,
  signal?: AbortSignal,
): Promise<ConversationPlacementResponse> {
  return fetchJson<ConversationPlacementResponse>(
    `/api/conversations/${conversationId}/placement`,
    { ...jsonRequest("PUT", input), signal },
  );
}

export async function setProjectConversationPin(
  projectId: string,
  conversationId: string,
  isPinned: boolean,
): Promise<ProjectConversationRead> {
  return fetchJson<ProjectConversationRead>(
    `/api/projects/${projectId}/conversations/${conversationId}/pin`,
    jsonRequest("PATCH", { is_pinned: isPinned }),
  );
}

export async function setConversationGlobalPin(
  conversationId: string,
  isPinned: boolean,
): Promise<ConversationDetail> {
  return fetchJson<ConversationDetail>(
    `/api/conversations/${conversationId}/pin`,
    jsonRequest("PATCH", { is_pinned: isPinned }),
  );
}

export async function getReadingPosition(conversationId: string): Promise<ReadingPositionResponse> {
  return fetchJson<ReadingPositionResponse>(`/api/conversations/${conversationId}/reading-position`, { signal: AbortSignal.timeout(10_000) });
}

export function syncReadingPosition(conversationId: string, input: import("./types").ReadingPositionSyncRequest): Promise<import("./types").ReadingPositionSyncResponse> {
  return fetchJson(`/api/conversations/${conversationId}/reading-position/sync`, { ...jsonRequest("POST", input), signal: AbortSignal.timeout(10_000) });
}

export async function recordRecentConversation(
  conversationId: string,
  input: RecentItemInput = {},
): Promise<RecentItemRead> {
  return fetchJson<RecentItemRead>(
    `/api/conversations/${conversationId}/recent`,
    jsonRequest("POST", input),
  );
}

export async function getRecentItems(): Promise<RecentItemRead[]> {
  return fetchJson<RecentItemRead[]>("/api/recent-items");
}

export async function searchConversations(input: {
  q: string;
  readerFind?: boolean;
  matchOffset?: number;
  matchDocumentId?: string;
  grouped?: boolean; termsMode?: boolean; sort?: "relevance" | "content_updated" | "imported";
  limit?: number;
  offset?: number;
  conversationId?: string;
  projectId?: string;
  documentType?: string;
  role?: string;
  statusScope?: "active" | "archived" | "all";
  dateFrom?: string;
  dateTo?: string;
  tagId?: string;
  duplicateOf?: string;
  signal?: AbortSignal;
}): Promise<SearchResponse> {
  const params = new URLSearchParams({
    q: input.q,
    limit: String(input.limit ?? 20),
    offset: String(input.offset ?? 0),
  });
  if (input.conversationId) {
    params.set("conversation_id", input.conversationId);
  }
  if (input.readerFind) params.set("reader_find", "true");
  if (input.matchOffset) params.set("match_offset", String(input.matchOffset));
  if (input.matchDocumentId) params.set("match_document_id", input.matchDocumentId);
  if (input.projectId) {
    params.set("project_id", input.projectId);
  }
  if (input.documentType) {
    params.set("document_type", input.documentType);
  }
  if (input.role) {
    params.set("role", input.role);
  }
  if (input.statusScope) params.set("status_scope", input.statusScope);
  if (input.dateFrom) params.set("date_from", input.dateFrom);
  if (input.dateTo) params.set("date_to", input.dateTo);
  if (input.tagId) params.set("tag_id", input.tagId);
  if (input.duplicateOf) params.set("duplicate_of", input.duplicateOf);
  if (input.termsMode) params.set("terms_mode", "true");
  if (input.sort) params.set("sort", input.sort);
  return fetchJson<SearchResponse>(`/api/search${input.grouped ? "/conversations" : ""}?${params.toString()}`, { signal: input.signal });
}

export async function reindexSearch(input: { conversationId?: string } = {}): Promise<SearchReindexResponse> {
  return fetchJson<SearchReindexResponse>(
    "/api/search/reindex",
    jsonRequest("POST", input.conversationId ? { conversation_id: input.conversationId } : {}),
  );
}

export async function getConversationToc(
  conversationId: string,
  options: { messageId?: string; offset?: number; limit?: number; maxLevel?: number; role?: string; query?: string; startOrderKey?: string; endOrderKey?: string; signal?: AbortSignal } = {},
): Promise<TocResponse> {
  const params = new URLSearchParams({
    offset: String(options.offset ?? 0),
    limit: String(options.limit ?? 200),
  });
  if (options.messageId) params.set("message_id", options.messageId);
  if (options.maxLevel) params.set("max_level", String(options.maxLevel));
  if (options.role) params.set("role", options.role);
  if (options.query) params.set("q", options.query);
  if (options.startOrderKey) params.set("start_order_key", options.startOrderKey);
  if (options.endOrderKey) params.set("end_order_key", options.endOrderKey);
  return fetchJson<TocResponse>(`/api/conversations/${conversationId}/toc?${params.toString()}`, { signal: options.signal });
}

export async function queueConversationArchiveExport(
  conversationId: string,
  options: { includeDescription?: boolean; includeAnnotations?: boolean; includeNotebook?: boolean } = {},
): Promise<BackgroundTaskRead> {
  const params = new URLSearchParams({
    include_description: String(options.includeDescription ?? false),
    include_annotations: String(options.includeAnnotations ?? false),
    include_notebook: String(options.includeNotebook ?? false),
  });
  return fetchJson<BackgroundTaskRead>(`/api/conversations/${conversationId}/exports?${params.toString()}`, {
    method: "POST",
    headers: { "Idempotency-Key": `cr-export-${conversationId}-${Date.now()}` },
  });
}

export type ConversationExportRequest = {
  format: "markdown_v2" | "canjson_v2" | "markdown_bundle" | "canjson_bundle" | "context_package";
  message_ids?: string[];
  version_scope?: "current" | "all";
  include_metadata?: boolean;
  include_description?: boolean;
  annotation_scope?: "none" | "all";
  notebook_scope?: "none" | "current";
  include_source_refs?: boolean;
  toc_mode?: "none" | "message_index" | "bounded_headings";
  compression?: "none" | "gzip";
  context_scope?: "full_conversation" | "reading_scope";
  context_attachment_policy?: "include" | "metadata_only";
  context_split?: boolean;
  context_excluded_attachment_ids?: string[];
  continuation_policy?: "auto" | "raw_only";
  start_message_id?: string | null;
};

export function submitConversationExport(conversationId: string, options: ConversationExportRequest, key: string): Promise<BackgroundTaskRead> {
  return withRequestDeadline(signal => fetchJson<BackgroundTaskRead>(`/api/conversations/${conversationId}/exports?background=true`, {
    signal, method: "POST", headers: { "Content-Type": "application/json", "Idempotency-Key": key },
    body: JSON.stringify(options),
  }));
}

export function readConversationExportRequest(conversationId: string, key: string): Promise<{ task: BackgroundTaskRead | null }> {
  return withRequestDeadline(signal => fetchJson<{ task: BackgroundTaskRead | null }>(
    `/api/conversations/${conversationId}/exports/by-request/${encodeURIComponent(key)}`, { signal, cache: "no-store" }));
}

export async function queueConversationContextPackageExport(
  conversationId: string,
  options: { scope: "full_conversation" | "reading_scope"; startMessageId?: string | null; attachmentPolicy?: "include" | "metadata_only"; continuationPolicy?: "auto" | "raw_only" },
): Promise<BackgroundTaskRead> {
  return fetchJson<BackgroundTaskRead>(`/api/conversations/${conversationId}/exports`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "Idempotency-Key": `context-export-${conversationId}-${options.scope}-${Date.now()}`,
    },
    body: JSON.stringify({
      format: "context_package",
      context_scope: options.scope,
      context_attachment_policy: options.attachmentPolicy ?? "include",
      continuation_policy: options.continuationPolicy ?? "auto",
      start_message_id: options.scope === "reading_scope" ? options.startMessageId : null,
    }),
  });
}

export async function queueConversationAttachmentBundleExport(
  conversationId: string,
  format: "markdown_bundle" | "canjson_bundle",
  options: {
    includeDescription?: boolean;
    includeAnnotations?: boolean;
    includeNotebook?: boolean;
    includeSourceRefs?: boolean;
  } = {},
): Promise<BackgroundTaskRead> {
  return fetchJson<BackgroundTaskRead>(`/api/conversations/${conversationId}/exports`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "Idempotency-Key": `${format}-${conversationId}-${Date.now()}`,
    },
    body: JSON.stringify({
      format,
      include_description: options.includeDescription ?? false,
      annotation_scope: options.includeAnnotations ? "all" : "none",
      notebook_scope: options.includeNotebook ? "current" : "none",
      include_source_refs: options.includeSourceRefs ?? true,
    }),
  });
}

export async function queueSystemArchiveExport(includeArchived: boolean, key?: string): Promise<BackgroundTaskRead> {
  return fetchJson<BackgroundTaskRead>("/api/system/archive/exports", {
    signal: archiveRequestSignal(),
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "Idempotency-Key": key ?? `system-archive-${includeArchived}-${Date.now()}`,
    },
    body: JSON.stringify({ include_archived: includeArchived }),
  });
}

export async function restoreSystemArchive(file: File): Promise<{ status: string; restored: Record<string, number> }> {
  const body = new FormData();
  body.append("file", file);
  return fetchJson<{ status: string; restored: Record<string, number> }>("/api/system/archive/restore", {
    method: "POST",
    body,
  });
}

export async function createShare(
  conversationId: string,
  input: ShareCreateInput,
  requestKey?: string,
): Promise<ShareCreateResponse> {
  const share = await fetchJson<ShareCreateResponse>(
    `/api/conversations/${conversationId}/shares`,
    { ...jsonRequest("POST", input), headers: { "Content-Type": "application/json", ...(requestKey ? { "Idempotency-Key": requestKey } : {}) } },
  );
  return normalizeShareUrl(share);
}

export async function getConversationShares(conversationId: string): Promise<ShareRead[]> {
  const shares = await fetchJson<ShareRead[]>(`/api/conversations/${conversationId}/shares`);
  return shares.map(normalizeShareUrl);
}

export async function revokeShare(shareId: string): Promise<ShareRead> {
  return normalizeShareUrl(await fetchJson<ShareRead>(`/api/shares/${shareId}/revoke`, { method: "POST" }));
}

export async function getOwnedShare(shareId: string, signal?: AbortSignal): Promise<ShareRead> {
  return normalizeShareUrl(await fetchJson<ShareRead>(`/api/shares/${shareId}`, { signal }));
}

export async function previewShare(
  conversationId: string,
  input: ShareCreateInput,
  anchorMessageId?: string,
  signal?: AbortSignal,
): Promise<SharePreviewResponse> {
  const params = new URLSearchParams();
  if (anchorMessageId) params.set("anchor_message_id", anchorMessageId);
  const suffix = params.size ? `?${params.toString()}` : "";
  return fetchJson<SharePreviewResponse>(
    `/api/conversations/${conversationId}/shares/preview${suffix}`,
    { ...jsonRequest("POST", input), signal },
  );
}

export function getNewMessageChanges(
  conversationId: string,
  signal?: AbortSignal,
): Promise<ReadingContentChangesResponse> {
  return fetchJson<ReadingContentChangesResponse>(
    `/api/conversations/${conversationId}/new-messages`,
    { signal },
  );
}

export function captureNewMessageBaseline(
  conversationId: string,
): Promise<ReadingContentBaselineResponse> {
  return fetchJson<ReadingContentBaselineResponse>(
    `/api/conversations/${conversationId}/new-messages/baseline`,
    jsonRequest("POST", {}),
  );
}

export async function updateShare(shareId: string, input: ShareUpdateInput, signal?: AbortSignal): Promise<ShareRead> {
  return normalizeShareUrl(await fetchJson<ShareRead>(`/api/shares/${shareId}`, { ...jsonRequest("PATCH", input), signal }));
}

export function getPersonalArchiveCapabilities(): Promise<{ maximum_upload_bytes: number; upload_lifetime_hours: number }> {
  return fetchJson("/api/me/archive/capabilities", { signal: archiveRequestSignal() });
}

export function getPersonalArchiveTasks(before?: string): Promise<BackgroundTaskRead[]> {
  return fetchJson(`/api/me/archive/tasks?limit=30${before ? `&before=${encodeURIComponent(before)}` : ""}`, { signal: archiveRequestSignal() });
}

export function queuePersonalArchiveExport(includeArchived: boolean, key: string): Promise<BackgroundTaskRead> {
  return fetchJson("/api/me/archive/exports", {
    signal: archiveRequestSignal(),
    ...jsonRequest("POST", { include_archived: includeArchived }),
    headers: { "Content-Type": "application/json", "Idempotency-Key": key },
  });
}

export function confirmPersonalArchiveRestore(previewId: string, digest: string, includePreferences: boolean): Promise<BackgroundTaskRead> {
  return fetchJson("/api/me/archive/restores", { ...jsonRequest("POST", {
    preview_job_id: previewId, content_digest: digest, include_preferences: includePreferences,
  }), signal: archiveRequestSignal() });
}

export function discardPersonalArchiveUpload(previewId: string): Promise<void> {
  return fetchJson(`/api/me/archive/previews/${encodeURIComponent(previewId)}`, { method: "DELETE", signal: archiveRequestSignal() });
}

export function uploadPersonalArchive(file: File, key: string, onProgress: (percent: number) => void): { promise: Promise<BackgroundTaskRead>; cancel: () => void } {
  return uploadDataArchive("/api/me/archive/previews", file, key, onProgress);
}

export function uploadSystemArchive(file: File, key: string, onProgress: (percent: number) => void): { promise: Promise<BackgroundTaskRead>; cancel: () => void } {
  return uploadDataArchive("/api/system/archive/previews", file, key, onProgress);
}

function uploadDataArchive(url: string, file: File, key: string, onProgress: (percent: number) => void): { promise: Promise<BackgroundTaskRead>; cancel: () => void } {
  const generation = authenticationGeneration(), request = new XMLHttpRequest();
  const promise = new Promise<BackgroundTaskRead>((resolve, reject) => {
    request.open("POST", url);
    request.setRequestHeader("Idempotency-Key", key);
    request.upload.addEventListener("progress", (event) => { if (event.lengthComputable) onProgress(Math.round(event.loaded * 100 / event.total)); });
    request.addEventListener("load", () => {
      if (generation !== authenticationGeneration()) { reject(new Error("Account changed during upload.")); return; }
      let payload: unknown;
      try { payload = JSON.parse(request.responseText); } catch { payload = null; }
      if (request.status === 401) notifyAuthenticationFailure(generation);
      if (request.status >= 200 && request.status < 300) resolve(payload as BackgroundTaskRead);
      else if (request.status === 507 || request.status === 503) {
        reject(new ApiRequestError(request.status === 507 ? "ARCHIVE_UPLOAD_STORAGE_FULL" : "ARCHIVE_UPLOAD_UNCONFIRMED",
          request.status, url));
      } else reject(new ApiRequestError(readApiError(payload, request.status), request.status, url));
    });
    request.addEventListener("error", () => reject(new Error("Archive upload interrupted. Reconnect and retry.")));
    request.addEventListener("abort", () => reject(new DOMException("Upload cancelled.", "AbortError")));
    const body = new FormData(); body.append("file", file); request.send(body);
  });
  return { promise, cancel: () => request.abort() };
}

export type ArchiveAccountTarget = { id: string; email: string | null; display_name: string | null; role: string };
export type ArchiveAccountChoice = { source_key: string; role: string; email: string | null; display_name: string | null;
  decision: "ROOT" | "NEW" | "EXISTING" | "UNSET"; target: ArchiveAccountTarget | null; suggested_target: ArchiveAccountTarget | null };
export type ArchiveAccountPage = { total: number; matched: number; unresolved: number; offset: number; limit: number;
  revision: string; items: ArchiveAccountChoice[] };
export function getSystemArchiveCapabilities(): Promise<{ maximum_upload_bytes: number; upload_lifetime_hours: number;
  additive_restore: boolean; smtp_configured: boolean }> {
  return fetchJson("/api/system/archive/capabilities", { signal: archiveRequestSignal() });
}
export function getSystemArchiveTasks(before?: string): Promise<BackgroundTaskRead[]> {
  return fetchJson(`/api/system/archive/tasks?limit=30${before ? `&before=${encodeURIComponent(before)}` : ""}`, { signal: archiveRequestSignal() });
}
export function getArchiveAccountChoices(previewId: string, offset: number, unresolvedOnly: boolean): Promise<ArchiveAccountPage> {
  return fetchJson(`/api/system/archive/previews/${encodeURIComponent(previewId)}/accounts?offset=${offset}&limit=20&unresolved_only=${unresolvedOnly}`);
}
export function findArchiveAccountTargets(q: string, offset = 0): Promise<{ total: number; items: ArchiveAccountTarget[] }> {
  return fetchJson(`/api/system/archive/account-targets?q=${encodeURIComponent(q)}&offset=${offset}&limit=20`);
}
export function saveArchiveAccountChoice(previewId: string, sourceKey: string, revision: string, target: string | null): Promise<{ revision: string }> {
  return fetchJson(`/api/system/archive/previews/${encodeURIComponent(previewId)}/accounts/${encodeURIComponent(sourceKey)}`, jsonRequest("PATCH", {
    base_revision: revision, decision: target ? "EXISTING" : "NEW", target_user_id: target,
  }));
}
export function confirmSystemArchiveRestore(previewId: string, digest: string, revision: string,
  systemConfigurationChoice: "keep_target" | "merge_non_conflicting" | "adopt_features" | "adopt_features_and_skills"): Promise<BackgroundTaskRead> {
  return fetchJson("/api/system/archive/restores", { ...jsonRequest("POST", { preview_job_id: previewId,
    content_digest: digest, ownership_revision: revision, system_configuration_choice: systemConfigurationChoice }), signal: archiveRequestSignal() });
}
export function discardSystemArchiveUpload(previewId: string): Promise<void> {
  return fetchJson(`/api/system/archive/previews/${encodeURIComponent(previewId)}`, { method: "DELETE", signal: archiveRequestSignal() });
}

export async function getMyShares(input: { status: string; q: string; conversationId?: string; offset: number }): Promise<OwnedSharePage> {
  const query = new URLSearchParams({ status: input.status, q: input.q, offset: String(input.offset), limit: "20" });
  if (input.conversationId) query.set("conversation_id", input.conversationId);
  const result = await fetchJson<OwnedSharePage>(`/api/shares?${query}`);
  return { ...result, items: result.items.map(normalizeShareUrl) };
}

export function revokeShares(shareIds: string[]): Promise<{ results: ShareBatchResult[] }> {
  return fetchJson(`/api/shares/revoke-batch`, jsonRequest("POST", { share_ids: shareIds }));
}

export async function getSharedConversation(token: string): Promise<SharedConversationBootstrap> {
  const response = await fetchJson<SharedConversationBootstrap>(`/api/shared/${encodeURIComponent(token)}`);
  return { ...response, share: normalizeShareUrl(response.share) };
}

export async function getCleanupRules({ signal }: { signal?: AbortSignal } = {}): Promise<CleanupRuleRead[]> {
  return fetchJson<CleanupRuleRead[]>("/api/content-cleanup/rules", { signal: cleanupReadSignal(signal) });
}

export async function createCleanupRule(input: { name: string; match_value: string; case_sensitive?: boolean; role_filter?: string | null; matcher_mode?: "EXACT" | "NORMALIZED" | "APPROXIMATE"; boundary_mode?: "ANYWHERE" | "WHOLE_LINE" | "BLOCK_END" }): Promise<CleanupRuleRead> {
  return fetchJson<CleanupRuleRead>("/api/content-cleanup/rules", jsonRequest("POST", input));
}

export async function updateCleanupRule(ruleId: string, input: { base_edit_token?: string; current_revision_id?: string; name?: string; status?: "ACTIVE" | "DISABLED"; match_value?: string; case_sensitive?: boolean; role_filter?: string | null; matcher_mode?: "EXACT" | "NORMALIZED" | "APPROXIMATE"; boundary_mode?: "ANYWHERE" | "WHOLE_LINE" | "BLOCK_END" }, signal?: AbortSignal): Promise<CleanupRuleRead> {
  return fetchJson<CleanupRuleRead>(`/api/content-cleanup/rules/${ruleId}`, { ...jsonRequest("PATCH", input), signal: cleanupReadSignal(signal) });
}

export async function deleteCleanupRule(ruleId: string, signal?: AbortSignal): Promise<void> {
  await fetchJson<void>(`/api/content-cleanup/rules/${ruleId}`, { method: "DELETE", signal: cleanupReadSignal(signal) });
}

export async function trialCleanupRule(input: import("./types").CleanupRuleTrialInput, signal?: AbortSignal): Promise<import("./types").CleanupRuleTrial> {
  return fetchJson("/api/content-cleanup/rules/trial", { ...jsonRequest("POST", input), signal: cleanupReadSignal(signal) });
}

export async function learnCleanupRule(input: import("./types").CleanupRuleTrialInput, token: string, signal?: AbortSignal): Promise<CleanupRuleRead> {
  return fetchJson("/api/content-cleanup/rules/learn", { ...jsonRequest("POST", { ...input, confirmed: true, preview_token: token }), signal: cleanupReadSignal(signal) });
}

export async function getCleanupRuleRevisions(id: string, offset = 0, signal?: AbortSignal): Promise<CleanupRuleRead[]> {
  return fetchJson(`/api/content-cleanup/rules/${id}/revisions?limit=20&offset=${offset}`, { signal: cleanupReadSignal(signal) });
}

export async function getCleanupExceptions(offset = 0, signal?: AbortSignal): Promise<import("./types").CleanupReviewPage<import("./types").CleanupException>> {
  return fetchJson(`/api/content-cleanup/exceptions?limit=20&offset=${offset}`, { signal: cleanupReadSignal(signal) });
}

export async function deleteCleanupException(id: string, signal?: AbortSignal): Promise<void> {
  await fetchJson(`/api/content-cleanup/exceptions/${id}`, { method: "DELETE", signal: cleanupReadSignal(signal) });
}

export async function getCleanupExceptionPreview(scanId: string, occurrenceId: string, signal?: AbortSignal): Promise<import("./types").CleanupExceptionPreview> {
  return fetchJson(`/api/content-cleanup/scans/${scanId}/occurrences/${occurrenceId}/exception`, { signal: cleanupReadSignal(signal) });
}

export async function saveCleanupException(scanId: string, occurrenceId: string, token: string, signal?: AbortSignal): Promise<{ id: string; scan?: CleanupScanRead }> {
  return fetchJson(`/api/content-cleanup/scans/${scanId}/occurrences/${occurrenceId}/exception`, { ...jsonRequest("POST", { confirmed: true, preview_token: token }), signal: cleanupReadSignal(signal) });
}

export async function scanExistingConversations(requestId?: string, signal?: AbortSignal, selected?: string[]): Promise<CleanupScanRead> {
  // Older global endpoints ignore the body. Only /scans understands explicit selections.
  const request = jsonRequest("POST", selected === undefined ? {} : {
    source: "BATCH", scope_type: "SELECTED_CONVERSATIONS", conversation_ids: selected,
  });
  return fetchJson<CleanupScanRead>(selected === undefined ? "/api/content-cleanup/rules/scan-existing" : "/api/content-cleanup/scans", {
    ...request, signal: cleanupReadSignal(signal),
    headers: { ...request.headers, ...(requestId ? { "Idempotency-Key": requestId } : {}) },
  });
}

export async function getGlobalCleanupScanRequest(requestId: string, signal?: AbortSignal): Promise<
  { found: false } | { found: true; job_id: string; status: string; scan: CleanupScanRead | null }
> {
  return fetchJson(`/api/content-cleanup/rules/scan-existing/requests/${encodeURIComponent(requestId)}`, { signal: cleanupReadSignal(signal) });
}

export async function createCleanupScan(input: { source?: "READER" | "BATCH"; scope_type: "CURRENT_CONVERSATION" | "SELECTED_CONVERSATIONS" | "ALL_ACTIVE"; conversation_ids: string[]; message_id?: string; selection_start_offset?: number; selection_end_offset?: number; selection_text?: string }): Promise<CleanupScanRead> {
  return fetchJson<CleanupScanRead>("/api/content-cleanup/scans", jsonRequest("POST", input));
}

function cleanupReadSignal(signal?: AbortSignal) {
  const timeout = AbortSignal.timeout(20_000);
  return signal ? AbortSignal.any([signal, timeout]) : timeout;
}

export async function getCleanupScan(scanId: string, signal?: AbortSignal): Promise<CleanupScanRead> {
  return fetchJson<CleanupScanRead>(`/api/content-cleanup/scans/${scanId}`, { signal: cleanupReadSignal(signal) });
}

export async function getPendingCleanupScans(): Promise<CleanupScanRead[]> {
  return fetchJson<CleanupScanRead[]>("/api/content-cleanup/scans/pending");
}

export async function getCleanupOccurrences(scanId: string, input: { limit?: number; offset?: number } = {}): Promise<CleanupOccurrenceRead[]> {
  const params = new URLSearchParams();
  if (input.limit != null) params.set("limit", String(input.limit));
  if (input.offset != null) params.set("offset", String(input.offset));
  const query = params.size ? `?${params.toString()}` : "";
  return fetchJson<CleanupOccurrenceRead[]>(`/api/content-cleanup/scans/${scanId}/occurrences${query}`);
}

export async function updateCleanupDecisions(scanId: string, decisions: Array<{ occurrence_id: string; decision: "DELETE" | "KEEP" }>, signal?: AbortSignal, protectionToken?: string): Promise<CleanupScanRead> {
  return fetchJson<CleanupScanRead>(`/api/content-cleanup/scans/${scanId}/decisions`, { ...jsonRequest("PATCH", { decisions, protection_token: protectionToken }), signal: cleanupReadSignal(signal) });
}

export async function getCleanupOccurrence(scanId: string, occurrenceId: string, signal?: AbortSignal): Promise<CleanupOccurrenceRead> {
  return fetchJson(`/api/content-cleanup/scans/${scanId}/occurrences/${occurrenceId}`, { signal: cleanupReadSignal(signal) });
}

export async function saveCleanupRanges(scanId: string, occurrenceId: string, input: {
  base_edit_token: string; ranges: import("./types").CleanupRemovalRange[] | null;
}, signal?: AbortSignal): Promise<CleanupScanRead> {
  return fetchJson(`/api/content-cleanup/scans/${scanId}/occurrences/${occurrenceId}/removal-ranges`, {
    ...jsonRequest("PUT", input), signal: cleanupReadSignal(signal),
  });
}

export async function applyCleanupScan(scanId: string, previewToken?: string): Promise<CleanupApplyResult> {
  return fetchJson<CleanupApplyResult>(`/api/content-cleanup/scans/${scanId}/apply`, jsonRequest("POST", { preview_token: previewToken }));
}

export async function getImportCleanupScans(importId: string, signal?: AbortSignal): Promise<CleanupScanRead[]> {
  return fetchJson(`/api/content-cleanup/scans/pending?import_id=${encodeURIComponent(importId)}`, { signal: cleanupReadSignal(signal) });
}

export async function getCleanupOutcome(scanId: string, signal?: AbortSignal): Promise<import("./types").CleanupOutcome> {
  return fetchJson(`/api/content-cleanup/scans/${scanId}/outcome`, { signal: cleanupReadSignal(signal) });
}

export async function getCleanupReviewPage(scanId: string, filter: import("./types").CleanupReviewFilter, offset = 0, signal?: AbortSignal): Promise<import("./types").CleanupCandidatePage> {
  const params = new URLSearchParams({ limit: "50", offset: String(offset) });
  for (const [key, value] of Object.entries(filter)) if (value !== undefined) params.set(key, String(value));
  return fetchJson(`/api/content-cleanup/scans/${scanId}/review?${params}`, { signal: cleanupReadSignal(signal) });
}

export async function getCleanupReviewGroups(scanId: string, offset = 0, signal?: AbortSignal, q = ""): Promise<import("./types").CleanupReviewPage<import("./types").CleanupReviewGroup>> {
  const params = new URLSearchParams({ limit: "100", offset: String(offset) });
  if (q) params.set("q", q);
  return fetchJson(`/api/content-cleanup/scans/${scanId}/groups?${params}`, { signal: cleanupReadSignal(signal) });
}

export async function updateCleanupFilter(scanId: string, filter: import("./types").CleanupReviewFilter, decision: "DELETE" | "KEEP", signal?: AbortSignal, protectionToken?: string): Promise<{ matched: number; scan: CleanupScanRead }> {
  return fetchJson(`/api/content-cleanup/scans/${scanId}/decisions/filter`, { ...jsonRequest("PATCH", { ...filter, decision, all_matching: true, protection_token: protectionToken }), signal: cleanupReadSignal(signal) });
}

export async function getCleanupProtectionPreview(scanId: string, input: import("./types").CleanupReviewFilter & { occurrence_ids?: string[]; offset?: number }, signal?: AbortSignal): Promise<import("./types").CleanupProtectionPreview> {
  return fetchJson(`/api/content-cleanup/scans/${scanId}/protection-preview`, { ...jsonRequest("POST", input), signal: cleanupReadSignal(signal) });
}

export async function getCleanupComparison(scanId: string, offset = 0, signal?: AbortSignal): Promise<{
  previous_scan_id: string; scan_id: string; total: number; limit: number; offset: number; excluded_targets: number;
  items: { rule_id: string; rule_name: string; before: number; after: number; added: number; removed: number;
    source_changed_before: number; source_changed_after: number; before_revisions: number[]; after_revisions: number[] }[];
}> {
  return fetchJson(`/api/content-cleanup/scans/${scanId}/comparison?limit=20&offset=${offset}`, { signal: cleanupReadSignal(signal) });
}

export async function getCleanupPreview(scanId: string, offset = 0, signal?: AbortSignal): Promise<import("./types").CleanupPreview> {
  return fetchJson(`/api/content-cleanup/scans/${scanId}/preview?limit=10&offset=${offset}`, { signal: cleanupReadSignal(signal) });
}

export async function rescanCleanup(scanId: string, requestId?: string, signal?: AbortSignal): Promise<CleanupScanRead> {
  return fetchJson(`/api/content-cleanup/scans/${scanId}/rescan`, { method: "POST", signal: cleanupReadSignal(signal), headers: requestId ? { "Idempotency-Key": requestId } : {} });
}

export async function getCleanupRescanRequest(scanId: string, requestId: string, signal?: AbortSignal): Promise<
  { found: false } | { found: true; job_id: string; status: string; scan: CleanupScanRead | null }
> {
  return fetchJson(`/api/content-cleanup/scans/${scanId}/rescan-requests/${encodeURIComponent(requestId)}`, { signal: cleanupReadSignal(signal) });
}

export async function dismissCleanupScan(scanId: string, signal?: AbortSignal): Promise<void> {
  await fetchJson<void>(`/api/content-cleanup/scans/${scanId}`, { method: "DELETE", signal: cleanupReadSignal(signal) });
}

export async function getCleanupDismissal(scanId: string, signal?: AbortSignal): Promise<
  { status: "DISMISSED"; dismissed_at: string } | { status: "REVIEW"; scan: CleanupScanRead }
> {
  return fetchJson(`/api/content-cleanup/scans/${scanId}/dismissal`, { signal: cleanupReadSignal(signal) });
}

function needsImportParts(files: File[]) {
  return files.reduce((sum, file) => sum + file.size, 0) > IMPORT_PART_BYTES;
}

export async function createAdaptiveImportSession(
  files: File[],
  repairProfileId?: string | null,
  targetProjectId?: string | null,
  options?: { requestId: string; signal?: AbortSignal; onProgress?: (value: UploadProgress) => void; appendTarget?: string },
): Promise<AdaptiveImportSession> {
  const path = "/api/adaptive-import/sessions";
  const generation = authenticationGeneration(), session = serverSession(), controller = new AbortController();
  if (session.status === "sign-in-required" || session.status === "unavailable") {
    throw new ApiRequestError("Server access is paused. Your local files are retained.", session.status === "sign-in-required" ? 401 : 503, path);
  }
  const requestId = options?.requestId ?? crypto.randomUUID();
  const signal = options?.signal ? AbortSignal.any([controller.signal, options.signal]) : controller.signal;
  const changed = () => controller.abort();
  const report = (value: UploadProgress) => {
    if (generation === authenticationGeneration()) options?.onProgress?.(value);
  };
  async function post(url: string, data: FormData, headers: Record<string, string>, onProgress: typeof report) {
    const response = await sendUpload(`${API_BASE_URL}${url}`, data, {
      headers: { Accept: "application/json", ...headers }, signal, onProgress,
    });
    if (generation !== authenticationGeneration()) throw new Error("Account changed");
    observeSessionResponse(response, session.userId);
    if (response.status === 401) notifyAuthenticationFailure(generation, response.headers.get("X-Chat-Reader-Auth-Reason"));
    if (!response.ok) throw await getApiRequestError(response, url);
    return response.json();
  }
  window.addEventListener(AUTH_GENERATION_CHANGED_EVENT, changed);
  try {
    let result: AdaptiveImportSession;
    if (needsImportParts(files)) {
      const url = `/api/adaptive-import/requests/${encodeURIComponent(requestId)}/chunks`;
      result = await uploadImportParts(files, signal, report,
        sources => withRequestDeadline(deadline => fetchJson(url, { ...jsonRequest("PUT", {
          files: sources, repair_profile_id: repairProfileId ?? undefined, target_project_id: targetProjectId ?? undefined,
          append_target: options?.appendTarget,
        }), signal: deadline }), signal),
        (form, offset, digest, progress) => post(`${url}?offset=${offset}`, form, { "X-Chunk-SHA256": digest }, progress));
    } else {
      const formData = new FormData();
      for (const file of files) formData.append("files", file);
      if (repairProfileId) formData.append("repair_profile_id", repairProfileId);
      if (targetProjectId) formData.append("target_project_id", targetProjectId);
      result = await post(path, formData, { "Idempotency-Key": requestId }, report);
    }
    if (generation !== authenticationGeneration()) throw new Error("Account changed");
    if (!result || typeof result.import_id !== "string" || !result.import_id || typeof result.state !== "string") {
      throw new Error("IMPORT_UPLOAD_RECEIPT_INVALID");
    }
    return result;
  } finally { window.removeEventListener(AUTH_GENERATION_CHANGED_EVENT, changed); }
}

export type AdaptiveUploadReceipt = { import_id: string; task_id: string; status: string };
export function getAdaptiveUploadReceipt(requestId: string, signal?: AbortSignal): Promise<{ receipt: AdaptiveUploadReceipt | null }> {
  return withRequestDeadline(async deadline => {
    const generation = authenticationGeneration();
    const result = await fetchJson<{ receipt: AdaptiveUploadReceipt | null }>(
      `/api/adaptive-import/requests/${encodeURIComponent(requestId)}`, { signal: deadline });
    if (generation !== authenticationGeneration()) throw new Error("Account changed");
    if (!result || !Object.hasOwn(result, "receipt") || (result.receipt !== null
      && (!result.receipt || typeof result.receipt.import_id !== "string" || !result.receipt.import_id))) {
      throw new Error("IMPORT_UPLOAD_RECEIPT_INVALID");
    }
    return result;
  }, signal);
}

export async function getAdaptiveImportSession(importId: string, signal?: AbortSignal): Promise<AdaptiveImportSession> {
  return withRequestDeadline(deadline => fetchJson<AdaptiveImportSession>(`/api/adaptive-import/sessions/${importId}`, { signal: deadline }), signal);
}

export async function resumeAdaptiveImportSession(importId: string, updatedAt: string): Promise<AdaptiveImportSession> {
  return withRequestDeadline(signal => fetchJson<AdaptiveImportSession>(
    `/api/adaptive-import/sessions/${importId}/resume`, {
      ...jsonRequest("POST", { expected_updated_at: updatedAt }), signal,
    },
  ));
}
export async function updateAdaptiveImportDestination(
  importId: string,
  targetProjectId: string | null,
): Promise<AdaptiveImportSession> {
  return withRequestDeadline(signal => fetchJson<AdaptiveImportSession>(`/api/adaptive-import/sessions/${importId}/destination`, {
    method: "PUT",
    signal,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ target_project_id: targetProjectId }),
  }));
}

export async function cancelAdaptiveImportSession(importId: string, updatedAt?: string): Promise<void> {
  const query = updatedAt ? `?${new URLSearchParams({ expected_updated_at: updatedAt })}` : "";
  await withRequestDeadline(signal => fetchJson<void>(`/api/adaptive-import/sessions/${importId}${query}`, { method: "DELETE", signal }));
}

export async function resolveAdaptiveImportGroups(
  importId: string,
  groups: Array<{ artifact_ids: string[]; display_name?: string }>,
): Promise<AdaptiveImportSession> {
  return fetchJson<AdaptiveImportSession>(`/api/adaptive-import/sessions/${importId}/groups`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ groups }),
  });
}

export async function reanalyzeAdaptiveImportSession(importId: string): Promise<AdaptiveImportSession> {
  return fetchJson<AdaptiveImportSession>(`/api/adaptive-import/sessions/${importId}/reanalyze`, { method: "POST" });
}

export async function replaceAdaptiveImportArtifact(
  importId: string,
  artifactId: string,
  file: File,
  expectedUpdatedAt?: string,
): Promise<AdaptiveImportSession> {
  const formData = new FormData();
  formData.append("file", file);
  if (expectedUpdatedAt) formData.append("expected_updated_at", expectedUpdatedAt);
  return fetchJson<AdaptiveImportSession>(`/api/adaptive-import/sessions/${importId}/artifacts/${artifactId}`, {
    method: "PUT",
    body: formData,
  });
}

export function excludeAdaptiveImportSource(importId: string, artifactId: string, expectedUpdatedAt: string): Promise<AdaptiveImportSession> {
  return withRequestDeadline(signal => fetchJson(
    `/api/adaptive-import/sessions/${importId}/artifacts/${artifactId}`,
    { ...jsonRequest("DELETE", { expected_updated_at: expectedUpdatedAt }), signal },
  ));
}

export async function mergeConversationTags(source: UserFeatureEntry<ConversationTagValue>, target: UserFeatureEntry<ConversationTagValue>) {
  return fetchJson<UserFeatureEntry<ConversationTagValue>>(`/api/user-feature-entries/conversation-tag/${source.id}/merge`,
    jsonRequest("POST", { target_id: target.id, source_revision: source.revision, target_revision: target.revision }));
}

export async function findShareCreation(conversationId: string, key: string): Promise<ShareCreateResponse | null> {
  const result = await fetchJson<ShareCreateResponse | null>(`/api/conversations/${encodeURIComponent(conversationId)}/share-creations/${encodeURIComponent(key)}`);
  return result ? normalizeShareUrl(result) : null;
}

export type UnfinishedImport = {
  import_id: string; state: string; status?: string; title: string; updated_at: string;
  recovery_mode?: AdaptiveImportSession["recovery_mode"];
  created_at?: string; target_project_id?: string | null; target_project_name?: string | null; analysis_task_id?: string | null;
  phase?: string; error_message?: string | null;
  source_cleanup?: AdaptiveImportSession["source_cleanup"];
  expires_at: string | null; source_available: boolean;
  source_status?: "available" | "missing";
  draft_status?: "ready" | "expired" | "missing";
  allowed_actions?: AdaptiveImportSession["allowed_actions"];
};
export type ImportSourcePreview = {
  import_id: string; group_id: string; family_id: string;
  conversation_count: number;
  sources: Array<{ artifact_id: string; filename: string; sha256: string; source_revision: number }>;
  preview: { title: string; message_count: number; messages: Array<{ role: string; content: string; content_truncated: boolean }> } | null;
};
export function getImportSourcePreview(importId: string, groupId: string, updatedAt: string, signal?: AbortSignal): Promise<ImportSourcePreview> {
  return withRequestDeadline(deadline => fetchJson(
    `/api/adaptive-import/sessions/${encodeURIComponent(importId)}/groups/${encodeURIComponent(groupId)}/source-preview?${new URLSearchParams({ expected_updated_at: updatedAt })}`,
    { signal: deadline },
  ), signal);
}
export function rebuildAdaptiveImportPreview(importId: string, updatedAt: string): Promise<AdaptiveImportSession> {
  return fetchJson(`/api/adaptive-import/sessions/${encodeURIComponent(importId)}/rebuild-preview`, {
    method: "POST", body: JSON.stringify({ expected_updated_at: updatedAt }),
  });
}
export function getUnfinishedImports(offset = 0, signal?: AbortSignal): Promise<{ items: UnfinishedImport[]; has_more: boolean; total?: number }> {
  return withRequestDeadline(deadline => fetchJson(`/api/adaptive-import/sessions?limit=20&offset=${offset}`, {
    signal: deadline, headers: { "X-Chat-Reader-Background": "1" },
  }), signal);
}

export async function getAdaptiveImportArchive(
  importId: string,
  artifactId: string,
  offset = 0,
  limit = 100,
  signal?: AbortSignal,
): Promise<AdaptiveArchiveCatalog> {
  const params = new URLSearchParams({ offset: String(offset), limit: String(limit) });
  const generation = authenticationGeneration();
  return withRequestDeadline(async deadline => {
    const catalog = await fetchJson<AdaptiveArchiveCatalog>(
      `/api/adaptive-import/sessions/${importId}/archives/${artifactId}?${params.toString()}`,
      { signal: deadline },
    );
    if (generation !== authenticationGeneration()) throw new Error("Account changed");
    return catalog;
  }, signal);
}

export async function updateAdaptiveImportArchive(
  importId: string,
  artifactId: string,
  expectedVersion: number,
  changes: Array<{ memberId: string; use: string; ownerDocumentIds: string[] }>,
  referenceChanges: Array<{ referenceId: string; targetMemberId: string | null }> = [],
): Promise<AdaptiveImportSession> {
  return fetchJson<AdaptiveImportSession>(`/api/adaptive-import/sessions/${importId}/archives/${artifactId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      expected_version: expectedVersion,
      changes: changes.map((change) => ({
        member_id: change.memberId,
        use: change.use,
        owner_document_ids: change.ownerDocumentIds,
      })),
      ...(referenceChanges.length ? { reference_changes: referenceChanges.map(change => ({
        reference_id: change.referenceId, target_member_id: change.targetMemberId,
      })) } : {}),
    }),
  });
}

export async function excludeAdaptiveImportGroup(importId: string, groupId: string): Promise<AdaptiveImportSession> {
  return fetchJson<AdaptiveImportSession>(`/api/adaptive-import/sessions/${importId}/groups/${groupId}`, {
    method: "DELETE",
  });
}

export type AdaptiveOperationOptions = {
  signal?: AbortSignal;
  taskId?: string;
  onQueued?: (taskId: string) => void;
  onTask?: (task: BackgroundTaskRead) => void;
};

export async function readAdaptiveOperationResult<T>(taskId: string, options: AdaptiveOperationOptions = {}): Promise<T> {
  const generation = authenticationGeneration();
  const path = `/api/tasks/${encodeURIComponent(taskId)}`;
  for (;;) {
    options.signal?.throwIfAborted();
    if (generation !== authenticationGeneration()) throw new Error("Account changed");
    // A finite read, not a total deadline for legitimate background work.
    // Keep the original task identity when a single read cannot finish.
    const task = await withRequestDeadline(deadline => fetchJson<BackgroundTaskRead>(path, {
      signal: deadline, headers: { "X-Chat-Reader-Background": "1" },
    }), options.signal).catch((error: unknown) => {
      if (error instanceof ApiRequestError && error.status === 404) {
        throw new ApiRequestError("The original task is unavailable. Check Tasks; do not resubmit it.", 409, path, "IMPORT_OPERATION_UNCONFIRMED");
      }
      throw error;
    });
    options.signal?.throwIfAborted();
    if (generation !== authenticationGeneration()) throw new Error("Account changed");
    if (!task || task.job_id !== taskId || !["queued", "processing", "cancelling", "committed", "failed", "cancelled"].includes(task.status)) {
      throw new ApiRequestError("The original task could not be confirmed. Check Tasks before continuing.", 409, path, "IMPORT_OPERATION_UNCONFIRMED");
    }
    options.onTask?.(task);
    if (task.status === "committed") {
      const result = task.result as Record<string, unknown> | null;
      if (!result || !result.operation_result || typeof result.operation_result !== "object" || Array.isArray(result.operation_result)) {
        throw new ApiRequestError("The operation result is unavailable. Reopen the import session.", 409, path, "IMPORT_OPERATION_UNCONFIRMED");
      }
      return result.operation_result as T;
    }
    if (["failed", "cancelled"].includes(task.status)) {
      throw new ApiRequestError("The import operation stopped. Check the original task before continuing.", 409, path,
        task.error_message === "IMPORT_RESOURCE_WAIT_EXPIRED" ? task.error_message : task.failure?.code ?? "IMPORT_OPERATION_UNCONFIRMED");
    }
    await new Promise<void>((resolve, reject) => {
      const abort = () => { clearTimeout(timer); reject(options.signal?.reason ?? new DOMException("Aborted", "AbortError")); };
      const timer = setTimeout(() => { options.signal?.removeEventListener("abort", abort); resolve(); }, 1500);
      options.signal?.addEventListener("abort", abort, { once: true });
      if (options.signal?.aborted) abort();
    });
  }
}

async function adaptiveOperationResult<T>(path: string, init: RequestInit, options: AdaptiveOperationOptions): Promise<T> {
  if (options.taskId) {
    options.onQueued?.(options.taskId);
    return readAdaptiveOperationResult<T>(options.taskId, options);
  }
  const generation = authenticationGeneration();
  let result: T | AdaptiveImportSession;
  try {
    result = await fetchJson<T | AdaptiveImportSession>(path, { ...init, signal: options.signal });
  } catch (error) {
    if (generation !== authenticationGeneration() || options.signal?.aborted) throw error;
    if (!(error instanceof ApiRequestError) || error.status >= 500) {
      // The queue transaction may have committed. A missing acknowledgement
      // must lead to a read-only Tasks check, not a repeated POST.
      throw new ApiRequestError("Submission is unconfirmed. Check the original task before continuing.", 409, path, "IMPORT_OPERATION_UNCONFIRMED");
    }
    throw error;
  }
  if (generation !== authenticationGeneration()) throw new Error("Account changed");
  const taskId = (result as AdaptiveImportSession)?.operation_task_id;
  if (!taskId) return result as T;
  options.onQueued?.(taskId);
  return readAdaptiveOperationResult<T>(taskId, options);
}

export async function checkAdaptiveFamilyHealth(importId: string, familyId: string, options: AdaptiveOperationOptions = {}): Promise<ImportFormatHealth> {
  return adaptiveOperationResult<ImportFormatHealth>(`/api/adaptive-import/sessions/${importId}/families/${familyId}/health`, { method: "POST" }, options);
}

export async function previewAdaptiveFamilyMapping(
  importId: string,
  familyId: string,
  input: { profileName: string; mappingSpec: Record<string, unknown>; sampleGroupId?: string },
  options: AdaptiveOperationOptions = {},
): Promise<AdaptiveMappingPreview> {
  return adaptiveOperationResult<AdaptiveMappingPreview>(`/api/adaptive-import/sessions/${importId}/families/${familyId}/mapping/preview`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      profile_name: input.profileName,
      mapping_spec: input.mappingSpec,
      sample_group_id: input.sampleGroupId,
    }),
  }, options);
}

export async function saveAdaptiveFamilyMapping(
  importId: string,
  familyId: string,
  input: { profileName: string; mappingSpec: Record<string, unknown> },
): Promise<AdaptiveImportSession> {
  return fetchJson<AdaptiveImportSession>(`/api/adaptive-import/sessions/${importId}/families/${familyId}/mapping`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ profile_name: input.profileName, mapping_spec: input.mappingSpec }),
  });
}

export async function selectAdaptiveFamilyProfile(importId: string, familyId: string, revisionId: string): Promise<AdaptiveImportSession> {
  return fetchJson<AdaptiveImportSession>(`/api/adaptive-import/sessions/${importId}/families/${familyId}/profile`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ revision_id: revisionId }),
  });
}

export async function getImportFormats(): Promise<ImportFormatProfile[]> {
  return fetchJson<ImportFormatProfile[]>("/api/import-formats");
}

export async function updateImportFormat(profileId: string, input: { name?: string; status?: "ACTIVE" | "DISABLED" }): Promise<ImportFormatProfile> {
  return fetchJson<ImportFormatProfile>(`/api/import-formats/${profileId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
}

export async function deleteImportFormat(profileId: string): Promise<void> {
  const response = await fetch(`/api/import-formats/${profileId}`, { method: "DELETE" });
  if (!response.ok) throw new Error(`Request failed (${response.status})`);
}

export async function getImportFormatRevisions(profileId: string): Promise<ImportFormatRevision[]> {
  return fetchJson<ImportFormatRevision[]>(`/api/import-formats/${profileId}/revisions`);
}

export async function unlockSharedConversation(token: string, password: string): Promise<void> {
  await fetchJson(`/api/shared/${encodeURIComponent(token)}/unlock`, jsonRequest("POST", { password }));
}

export async function getSharedMessageWindow(
  token: string,
  options: { offset?: number; limit?: number; anchorMessageId?: string; anchorBefore?: number } = {},
): Promise<MessageWindowResponse> {
  const params = new URLSearchParams({
    offset: String(options.offset ?? 0),
    limit: String(options.limit ?? 30),
  });
  if (options.anchorMessageId) params.set("anchor_message_id", options.anchorMessageId);
  if (options.anchorBefore !== undefined) params.set("anchor_before", String(options.anchorBefore));
  return fetchJson<MessageWindowResponse>(
    `/api/shared/${encodeURIComponent(token)}/message-window?${params.toString()}`,
  );
}

export async function getSharedReaderTurn(
  token: string,
  anchorMessageId?: string,
): Promise<ReaderTurnResponse> {
  const params = new URLSearchParams();
  if (anchorMessageId) params.set("anchor_message_id", anchorMessageId);
  const suffix = params.toString() ? `?${params.toString()}` : "";
  return fetchJson<ReaderTurnResponse>(`/api/shared/${encodeURIComponent(token)}/reader-turn${suffix}`);
}

export async function resolveSharedLocator(
  token: string,
  input: LocatorTargetRequest,
): Promise<ResolvedLocatorResponse> {
  return fetchJson<ResolvedLocatorResponse>(
    `/api/shared/${encodeURIComponent(token)}/resolve-locator`,
    jsonRequest("POST", input),
  );
}

export function findSharedConversation(token: string, options: {
  query: string; documentType?: string; role?: string; limit?: number; offset?: number;
  matchOffset?: number; matchDocumentId?: string; signal?: AbortSignal;
}): Promise<SearchResponse> {
  return fetchJson<SearchResponse>(`/api/shared/${encodeURIComponent(token)}/find`, {
    ...jsonRequest("POST", { q: options.query, document_type: options.documentType ?? "message",
      role: options.role, limit: options.limit ?? 50, offset: options.offset ?? 0,
      match_offset: options.matchOffset ?? 0, match_document_id: options.matchDocumentId }),
    signal: options.signal, cache: "no-store",
  });
}

export async function getSharedDialogueIndex(
  token: string,
  options: { offset?: number; limit?: number; anchorMessageId?: string } = {},
): Promise<DialogueIndexResponse> {
  const params = new URLSearchParams({
    offset: String(options.offset ?? 0),
    limit: String(options.limit ?? 80),
  });
  if (options.anchorMessageId) params.set("anchor_message_id", options.anchorMessageId);
  return fetchJson<DialogueIndexResponse>(
    `/api/shared/${encodeURIComponent(token)}/dialogue-index?${params.toString()}`,
  );
}

export async function getSharedToc(
  token: string,
  options: { messageId?: string; offset?: number; limit?: number; maxLevel?: number } = {},
): Promise<TocResponse> {
  const params = new URLSearchParams({
    offset: String(options.offset ?? 0),
    limit: String(options.limit ?? 200),
  });
  if (options.messageId) params.set("message_id", options.messageId);
  if (options.maxLevel) params.set("max_level", String(options.maxLevel));
  return fetchJson<TocResponse>(`/api/shared/${encodeURIComponent(token)}/toc?${params.toString()}`);
}

export async function getSharedMessageBlocks(
  token: string,
  messageId: string,
  options: { start?: number; limit?: number } = {},
): Promise<RenderBlockRead[]> {
  const params = new URLSearchParams({
    start: String(options.start ?? 0),
    limit: String(options.limit ?? 200),
  });
  return fetchJson<RenderBlockRead[]>(
    `/api/shared/${encodeURIComponent(token)}/messages/${messageId}/blocks?${params.toString()}`,
  );
}

export function getConversationExportUrl(
  conversationId: string,
  options: {
    format: "markdown_v2" | "canjson_v2" | "markdown" | "canonical_json";
    includeMetadata?: boolean;
    includeToc?: boolean;
    includeVersions?: boolean;
    includeDescription?: boolean;
    includeAnnotations?: boolean;
    includeNotebook?: boolean;
    includeSourceRefs?: boolean;
    tocMode?: "none" | "message_index" | "bounded_headings";
    compression?: "none" | "gzip";
    messageIds?: string[];
  },
): string {
  if (options.format === "markdown_v2") {
    const params = new URLSearchParams({
      include_metadata: String(options.includeMetadata ?? true),
      include_versions: String(options.includeVersions ?? false),
      include_description: String(options.includeDescription ?? false),
      toc_mode: options.tocMode ?? (options.includeToc ? "bounded_headings" : "none"),
      include_annotations: String(options.includeAnnotations ?? false),
      include_notebook: String(options.includeNotebook ?? false),
    });
    if (options.messageIds !== undefined) params.set("message_ids", options.messageIds.join(","));
    return `${API_BASE_URL}/api/conversations/${conversationId}/exports/markdown?${params.toString()}`;
  }
  if (options.format === "canjson_v2") {
    const params = new URLSearchParams({
      include_metadata: String(options.includeMetadata ?? true),
      include_description: String(options.includeDescription ?? false),
      include_versions: String(options.includeVersions ?? false),
      include_annotations: String(options.includeAnnotations ?? false),
      include_notebook: String(options.includeNotebook ?? false),
      include_source_refs: String(options.includeSourceRefs ?? true),
      compression: options.compression ?? "none",
    });
    if (options.messageIds !== undefined) params.set("message_ids", options.messageIds.join(","));
    return `${API_BASE_URL}/api/conversations/${conversationId}/exports/canjson?${params.toString()}`;
  }
  const params = new URLSearchParams({
    format: options.format,
    include_metadata: String(options.includeMetadata ?? true),
    include_toc: String(options.includeToc ?? true),
    include_versions: String(options.includeVersions ?? false),
    include_description: String(options.includeDescription ?? false),
    include_annotations: String(options.includeAnnotations ?? false),
    include_notebook: String(options.includeNotebook ?? false),
  });
  if (options.messageIds !== undefined) {
    params.set("message_ids", options.messageIds.join(","));
  }
  return `${API_BASE_URL}/api/conversations/${conversationId}/export?${params.toString()}`;
}

export async function getConversationEvents(
  conversationId: string,
  options: { limit?: number; offset?: number; eventType?: string; lineageOnly?: boolean; signal?: AbortSignal } = {},
): Promise<ConversationEventListResponse> {
  const params = new URLSearchParams({
    limit: String(options.limit ?? 50),
    offset: String(options.offset ?? 0),
  });
  if (options.eventType) {
    params.set("event_type", options.eventType);
  }
  if (options.lineageOnly) params.set("lineage_only", "true");
  return fetchJson<ConversationEventListResponse>(
    `/api/conversations/${conversationId}/events?${params.toString()}`,
    { signal: options.signal },
  );
}

function jsonRequest(method: string, body: unknown): RequestInit {
  return {
    method,
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
  };
}

async function fetchJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const requestGeneration = authenticationGeneration();
  const session = serverSession();
  const privatePath = !path.startsWith("/api/shared/") && !path.startsWith("/api/auth/") && path !== "/api/health";
  if (privatePath && (session.status === "sign-in-required" || session.status === "unavailable")) {
    throw new ApiRequestError("Server access is paused. Your local data is retained.", session.status === "sign-in-required" ? 401 : 503, path);
  }
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...init,
      // Conversation and task reads are mutable canonical data.  Letting the
      // browser HTTP cache satisfy a repeated GET can leave an editor showing
      // the pre-mutation version until the whole page is refreshed.
      cache: init.cache ?? "no-store",
      headers: {
        Accept: "application/json",
        ...init.headers,
    },
    });
  } catch {
    throw new Error("CONNECTION_FAILED");
  }
  if (requestGeneration === authenticationGeneration()) observeSessionResponse(response, session.userId);

  if (!response.ok) {
    if (
      response.status === 401 &&
      typeof window !== "undefined" &&
      !path.startsWith("/api/shared/") &&
      !path.startsWith("/api/auth/")
    ) {
      notifyAuthenticationFailure(requestGeneration, response.headers.get("X-Chat-Reader-Auth-Reason"));
    }
    throw await getApiRequestError(response, path);
  }
  if (response.status === 204) {
    return undefined as T;
  }

  return response.json() as Promise<T>;
}

async function getApiRequestError(response: Response, path: string): Promise<ApiRequestError> {
  const error = (message: string, code?: string) => new ApiRequestError(message, response.status, path, code, detail);
  let payload: { detail?: unknown; error?: { message?: string } } | undefined;
  try {
    payload = (await response.json()) as { detail?: unknown; error?: { message?: string } };
  } catch {
    // The response body is not guaranteed to be JSON.
  }

  const detail = payload?.detail && typeof payload.detail === "object" ? payload.detail as { code?: unknown; message?: unknown } : undefined;
  const code = typeof detail?.code === "string" ? detail.code : undefined;
  const localized = code ? localizedImportError(code) : null;
  if (localized) return error(localized, code);
  if (response.status >= 500) return error("服务暂时不可用，请稍后重试。", code);
  if (typeof payload?.error?.message === "string") {
    return error(payload.error.message, code);
  }
  if (typeof payload?.detail === "string") {
    if (response.status === 409 && /conversation changed|base version|revision|stale/i.test(payload.detail)) {
      return error("对话已在其他操作中更新。你的内容仍然保留，请加载最新状态后重试。", code);
    }
    return error(payload.detail, code);
  }
  if (code?.startsWith("CONTEXT_")) return error(code, code);
  if (typeof detail?.message === "string") return error(detail.message, code);

  return error(`${path} returned ${response.status}`, code);
}

function localizedImportError(code: string): string | null {
  const messages: Record<string, string> = {
    unsupported_source_profile: "文件不是受支持的对话导出格式。请选择标准化 JSON，并可同时选择对应的 Markdown。",
    json_required: "导入需要一个标准化 JSON 文件；Markdown 只能作为可选的正文配对文件。",
    invalid_import_form: "请选择一个 JSON 文件，并且最多选择一个对应的 Markdown 文件。",
    invalid_exporter_json: "JSON 无法解析为受支持的对话导出，请检查文件是否完整。",
    pairing_candidate_limit: "Markdown 中可疑的消息边界过多，无法在安全范围内完成配对。",
    pairing_complexity_limit: "JSON 与 Markdown 的差异过于复杂，无法在安全范围内完成配对。",
    pairing_timeout: "JSON 与 Markdown 配对超时，请检查是否选择了同一段对话的文件。",
    pairing_ambiguous: "JSON 与 Markdown 存在多个同等可靠的配对结果，无法确定消息对应关系。",
    alignment_failed: "无法建立可靠的 JSON 与 Markdown 消息对应关系。",
    JSON_INVALID: "JSON 文件不完整、编码错误或语法无效。请修正后替换文件。",
    NO_MESSAGE_STRUCTURE: "文件中没有找到可确认的消息结构。请替换文件或调整文件组合。",
    MARKDOWN_ENCODING_INVALID: "Markdown 不是有效的 UTF-8 文本。请转换编码后替换文件。",
    MARKDOWN_EMPTY: "Markdown 文件没有可导入内容。请替换文件或不导入这一项。",
    MARKDOWN_FENCE_UNCLOSED: "Markdown 中有未闭合的代码块。请修正后替换文件。",
    GROUP_AMBIGUOUS: "当前文件不能安全组成一个对话，请调整文件组合。",
    GROUPING_INCOMPLETE: "每个文件必须且只能属于一个对话组合。",
    SESSION_WOULD_BE_EMPTY: "最后一项不能排除，请替换它的源文件或重新选择文件。",
    SOURCE_UNSUPPORTED: "只支持 JSON、JSONL、GZip JSON 与 Markdown 文件。",
    FILE_EMPTY: "所选文件为空，请选择包含对话内容的文件。",
    FILE_TOO_LARGE: "所选文件超过当前单文件大小限制。",
    UPLOAD_STAGING_BUSY: "服务器正在处理另一个大文件，请稍后重试。",
    UPLOAD_MEMORY_PRESSURE: "服务器当前可用内存不足以安全分析所选文件。请减小单个文件或拆分批次后重试。",
    UPLOAD_QUEUE_FULL: "服务器的导入分析队列已满，请稍后重试。",
    UPLOAD_QUEUE_TIMEOUT: "服务器仍在分析其他大文件，本次尚未开始。请稍后重试。",
    SESSION_TOO_LARGE: "本批文件合计超过当前导入总容量限制，请分批导入。",
    SESSION_STATE_INVALID: "当前导入状态已经变化，请返回概览后重试。",
  };
  return messages[code] ?? null;
}

function readApiError(payload: unknown, statusCode: number): string {
  if (payload && typeof payload === "object") {
    const detail = (payload as { detail?: unknown }).detail;
    if (typeof detail === "string") return detail;
    if (detail && typeof detail === "object") {
      const message = (detail as { message?: unknown }).message;
      if (typeof message === "string" && message.trim()) return message;
    }
  }
  return `Attachment upload returned ${statusCode}`;
}

function normalizeShareUrl<T extends ShareRead>(share: T): T {
  if (!share.share_url || typeof window === "undefined") {
    return share;
  }
  try {
    const url = new URL(share.share_url);
    if (["localhost", "127.0.0.1", "0.0.0.0"].includes(url.hostname)) {
      return { ...share, share_url: `${window.location.origin}${url.pathname}${url.search}${url.hash}` };
    }
  } catch {
    // Preserve malformed legacy values so the management UI can report them.
  }
  return share;
}


export type ContinuationRevisionRead = {
  id: string; protocol_revision: string; declared_trust: string; created_at: string; members: Record<string, boolean>;
  source_metadata?: { reader_links?: import("./offline-continuation").ContinuationReaderLinks };
};
export function queueAttachmentDownload(conversationId: string, attachmentIds: string[], requestKey: string) {
  return fetchJson<BackgroundTaskRead>(`/api/conversations/${encodeURIComponent(conversationId)}/attachment-downloads`, {
    method: "POST", headers: { "Content-Type": "application/json", "Idempotency-Key": requestKey },
    body: JSON.stringify({ attachment_ids: attachmentIds }),
  });
}
const continuationPath = (id: string) => `/api/conversations/${encodeURIComponent(id)}/continuation`;
function readContinuation<T>(read: (signal: AbortSignal) => Promise<T>, signal?: AbortSignal): Promise<T> {
  const generation = authenticationGeneration();
  return withRequestDeadline(async deadline => {
    const value = await read(deadline);
    // Include response-body parsing: an old account's late read cannot refill
    // the cache after authentication has already cleared it.
    if (generation !== authenticationGeneration()) throw new Error("Account changed");
    return value;
  }, signal);
}
async function fetchContinuationMember(id: string, itemId: string, member: string, signal: AbortSignal) {
  const generation = authenticationGeneration();
  const path = `${continuationPath(id)}/revisions/${encodeURIComponent(itemId)}/members/${encodeURIComponent(member)}`;
  const session = serverSession();
  if (session.status === "sign-in-required" || session.status === "unavailable") {
    throw new ApiRequestError("Server access is paused. Your local data is retained.", session.status === "sign-in-required" ? 401 : 503, path);
  }
  const response = await fetch(path, { cache: "no-store", signal });
  if (generation === authenticationGeneration()) observeSessionResponse(response, session.userId);
  if (response.status === 401) notifyAuthenticationFailure(generation);
  if (!response.ok) throw await getApiRequestError(response, path);
  return response;
}
export const continuationApi = {
  guidance: (id: string, signal?: AbortSignal) => readContinuation(deadline => fetchJson<{ coverage: "none" | "declared" | "unknown"; index_digest: string | null; unindexed_messages: number | null; unindexed_characters: number | null; suggest_maintenance: boolean; message_threshold: number; character_threshold: number; source_revision: number }>(`${continuationPath(id)}/guidance`, { signal: deadline }), signal),
  updateFiles: (id: string, form: FormData) => fetchJson<{ generation: number; revision_id: string }>(`${continuationPath(id)}/files`, { method: "PUT", body: form }),
  state: (id: string, signal?: AbortSignal) => readContinuation(deadline => fetchJson<{ generation: number; adopted_revision_id: string | null; pending_return_task_id?: string | null }>(continuationPath(id), { signal: deadline }), signal),
  revisions: (id: string, offset = 0, signal?: AbortSignal) => readContinuation(deadline => fetchJson<ContinuationRevisionRead[]>(`${continuationPath(id)}/revisions?limit=30&offset=${offset}`, { signal: deadline }), signal),
  returnPackage: (id: string, form: FormData) => fetchJson<{ task_id: string }>(`${continuationPath(id)}/returns`, { method: 'POST', body: form }),
  returnReceipt: (id: string, key: string, signal?: AbortSignal) => readContinuation(deadline =>
    fetchJson<{ task: { task_id: string; status: string } | null }>(`${continuationPath(id)}/returns/by-request/${encodeURIComponent(key)}`, { signal: deadline }), signal),
  member: (id: string, _kind: 'revisions', itemId: string, member: string, signal?: AbortSignal) => readContinuation(async deadline =>
    (await fetchContinuationMember(id, itemId, member, deadline)).text(), signal),
  memberBytes: (id: string, itemId: string, member: "current" | "index", signal?: AbortSignal) => readContinuation(async deadline => {
    const response = await fetchContinuationMember(id, itemId, member, deadline);
    const reader = response.body?.getReader();
    if (!reader) throw new Error("Continuation response body unavailable");
    const limit = (member === "current" ? 1 : 8) * 1024 * 1024;
    const chunks: Uint8Array[] = [];
    let size = 0;
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        size += value.byteLength;
        if (size > limit) { await reader.cancel(); throw new Error("Continuation member exceeds its limit"); }
        chunks.push(value);
      }
    } finally { reader.releaseLock(); }
    const bytes = new Uint8Array(size);
    let offset = 0;
    for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength; }
    return bytes;
  }, signal),
};
