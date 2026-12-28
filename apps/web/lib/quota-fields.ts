// Account names, labels and units follow the server policy contract. Negative values never mean unlimited.
export const quotaFields = [
  ["background_tasks", "maximum_background_tasks", "每账户后台并行数（执行器最多 2 槽）", "Concurrent tasks per account (2 executor slots)", 0, 2, 2],
  ["append_legacy_indexes", "maximum_append_legacy_indexes", "追加旧协议所选条目数", "Legacy append selected items", 1, 2147483647, 250],
  ["context_part_mb", "maximum_context_part_mb", "Context 每包大小（MB，十进制）", "Context part size (decimal MB)", 1, 2147483647, 480],
  ["append_ranges", "maximum_append_ranges", "追加不连续区间数", "Append disjoint ranges", 1, 2147483647, 4096],
  ["append_decision_kib", "maximum_append_decision_kib", "追加选择请求（KiB）", "Append selection request (KiB)", 1, 2147483647, 256],
  ["markdown_message_mb", "maximum_markdown_message_mb", "Markdown 导入单条正文（MiB）", "Markdown imported message (MiB)", 0, 2147483647, 1],
  ["offline_compressed_mb", "maximum_offline_compressed_mb", "离线包下载（MiB）", "Offline package download (MiB)", 1, 2147483647, 512],
  ["offline_expanded_mb", "maximum_offline_expanded_mb", "离线包展开总量（MiB）", "Offline package expanded (MiB)", 1, 2147483647, 512],
  ["offline_entry_mb", "maximum_offline_entry_mb", "离线包单项（MiB）", "Offline package entry (MiB)", 1, 2147483647, 256],
  ["offline_checklist_targets", "maximum_offline_checklist_targets", "每份离线清单目标数", "Targets per offline checklist", 0, 2147483647, 50],
  ["support_message_chars", "maximum_support_message_chars", "支持请求和回复（字符）", "Support requests and replies (characters)", 0, 2147483647, 20000],
  ["attachment_queue_count", "maximum_attachment_queue_count", "每个附件上传队列的待处理文件数", "Pending files per attachment queue", 0, 2147483647, 100],
  ["archive_catalog_mb", "maximum_archive_catalog_mb", "ZIP 目录元数据（MiB）", "ZIP catalog metadata (MiB)", 1, 2147483647, 8],
  ["archive_catalog_links", "maximum_archive_catalog_links", "ZIP 目录引用数", "ZIP catalog references", 1, 2147483647, 32768],
  ["spool_record_mb", "maximum_spool_record_mb", "暂存记录元数据（MiB）", "Staged record metadata (MiB)", 1, 2147483647, 16],
  ["content_request_mb", "maximum_content_request_mb", "正文及批量操作请求（MiB）", "Content and batch request (MiB)", 0, 2147483647, 60],
  ["draft_line_mb", "maximum_draft_line_mb", "导入草稿单行（MiB）", "Import draft line (MiB)", 1, 2147483647, 1000],
  ["share_selected_count", "maximum_share_selected_count", "分享所选消息数", "Selected messages per share", 0, 2147483647, 10000],
  ["batch_action_count", "maximum_batch_action_count", "批量操作条目数", "Items per batch action", 0, 2147483647, 10000],
  ["notebook_blocks", "maximum_notebook_blocks", "每份笔记块数", "Blocks per notebook", 0, 2147483647, 5000],
  ["notebook_block_chars", "maximum_notebook_block_chars", "笔记单块（字符）", "Notebook block (characters)", 0, 2147483647, 50000],
  ["annotation_chars", "maximum_annotation_chars", "标注正文与摘录（字符）", "Annotation text / quote (characters)", 0, 2147483647, 20000],
  ["skill_members", "maximum_skill_members", "Skill 文件数", "Skill files", 1, 2147483647, 256],
  ["skill_member_mb", "maximum_skill_member_mb", "Skill 单文件（MiB）", "Skill member (MiB)", 1, 2147483647, 8],
  ["skill_expanded_mb", "maximum_skill_expanded_mb", "Skill 展开总量（MiB）", "Skill expanded (MiB)", 1, 2147483647, 32],
  ["skill_upload_mb", "maximum_skill_upload_mb", "Skill 上传包（MiB）", "Skill upload (MiB)", 1, 2147483647, 16],
  ["skill_text_kib", "maximum_skill_text_kib", "Skill 正文（KiB）", "Skill text (KiB)", 1, 2147483647, 512],
  ["canonical_ratio", "maximum_canonical_ratio", "Canonical 压缩比", "Canonical compression ratio", 1, 2147483647, 200],
  ["canonical_depth", "maximum_canonical_depth", "Canonical JSON 深度", "Canonical JSON depth", 1, 2147483647, 64],
  ["canonical_line_mb", "maximum_canonical_line_mb", "Canonical 单行（MiB）", "Canonical line (MiB)", 1, 2147483647, 32],
  ["canonical_messages", "maximum_canonical_messages", "标准格式消息数（不是轮数）", "Messages in standard format (not turns)", 0, 2147483647, 100000],
  ["bundle_depth", "maximum_bundle_depth", "归档路径层数", "Archive path depth", 1, 2147483647, 4],
  ["bundle_ratio", "maximum_bundle_ratio", "归档最大压缩比", "Archive compression ratio", 1, 2147483647, 100],
  ["bundle_objects", "maximum_bundle_objects", "归档附件对象数", "Attachment objects in archive", 0, 2147483647, 2000],
  ["bundle_entries", "maximum_bundle_entries", "归档文件与目录条目数", "Files and directories in archive", 0, 2147483647, 5000],
  ["bundle_object_mb", "maximum_bundle_object_mb", "ZIP 内单个文件（MiB）", "Per file inside ZIP (MiB)", 0, 2147483647, 256],
  ["bundle_expanded_mb", "maximum_bundle_expanded_mb", "归档解压后总量（MiB）", "Archive expanded size (MiB)", 0, 2147483647, 2048],
  ["bundle_compressed_mb", "maximum_bundle_compressed_mb", "归档压缩文件大小（MiB）", "Compressed archive size (MiB)", 0, 2147483647, 512],
  ["frozen_share_mb", "maximum_frozen_share_mb", "固定分享内容（MiB）", "Frozen share content (MiB)", 0, 2147483647, 24],
  ["frozen_share_blocks", "maximum_frozen_share_blocks", "固定分享内容块数", "Blocks per frozen share", 0, 2147483647, 50000],
  ["frozen_share_headings", "maximum_frozen_share_headings", "固定分享标题数", "Headings per frozen share", 0, 2147483647, 5000],
  ["frozen_share_messages", "maximum_frozen_share_messages", "固定分享消息数", "Messages per frozen share", 0, 2147483647, 5000],
  ["conversation_tag_count", "maximum_conversation_tag_count", "对话标签数", "Conversation tags", 0, 2147483647, 100],
  ["offline_checklist_count", "maximum_offline_checklist_count", "离线清单数", "Offline checklists", 0, 2147483647, 20],
  ["reading_list_count", "maximum_reading_list_count", "阅读清单条数", "Reading list entries", 0, 2147483647, 500],
  ["export_preset_count", "maximum_export_preset_count", "导出预设数", "Export presets", 0, 2147483647, 20],
  ["saved_search_count", "maximum_saved_search_count", "保存的搜索数", "Saved searches", 0, 2147483647, 20],
  ["message_edit_chars", "maximum_message_edit_chars", "编辑单条消息（字符）", "Characters per edited message", 0, 2147483647, 200000],
  [
    "import_files",
    "maximum_import_files",
    "每批来源文件数",
    "Files per import",
    0,
    2147483647,
    500,
  ],
  [
    "append_size_mb",
    "maximum_append_size_mb",
    "网页固定目标追加（MiB）",
    "Web append per file (MiB)",
    -1,
    2147483647,
    0,
  ],
  [
    "plugin_size_mb",
    "maximum_plugin_size_mb",
    "插件分块上传（MiB）",
    "Extension upload (MiB)",
    -1,
    2147483647,
    -1,
  ],
  [
    "import_total_mb",
    "maximum_import_total_mb",
    "普通导入总量（MiB）",
    "Total per ordinary import (MiB)",
    0,
    2147483647,
    0,
  ],
  [
    "attachment_size_mb",
    "maximum_attachment_size_mb",
    "单个附件（MiB）",
    "Per attachment (MiB)",
    0,
    2147483647,
    0,
  ],
  [
    "attachment_batch_count",
    "maximum_attachment_batch_count",
    "附件打包数量",
    "Attachments per download",
    0,
    2147483647,
    500,
  ],
  [
    "attachment_batch_mb",
    "maximum_attachment_batch_mb",
    "附件打包总量（MiB）",
    "Attachment download total (MiB)",
    0,
    2147483647,
    2048,
  ],
  [
    "export_batch_count",
    "maximum_export_batch_count",
    "整批导出的对话数",
    "Conversations per batch export",
    0,
    2147483647,
    5000,
  ],
  [
    "export_selected_count",
    "maximum_export_selected_count",
    "导出时指定的消息数",
    "Explicit messages per export",
    0,
    2147483647,
    100000,
  ],
  [
    "extension_devices",
    "maximum_extension_devices",
    "每个账户的插件设备数",
    "Extension devices per account",
    0,
    2147483647,
    32,
  ],
  [
    "extension_grant_days",
    "extension_grant_days",
    "新插件授权有效期（天）",
    "New browser grant lifetime (days)",
    1,
    3650,
    30,
  ],
] as const;
export type QuotaName = (typeof quotaFields)[number][0];
export const archiveProductQuotas = [
  "bundle_compressed_mb",
  "bundle_expanded_mb",
  "bundle_object_mb",
  "bundle_entries",
  "bundle_objects",
  "canonical_messages",
] as const;
export const quotaGroups = [
  { id: "upload", zh: "导入与附件", en: "Import and attachments", open: true,
    keys: ["import_total_mb", "import_files", "attachment_size_mb", "markdown_message_mb"] },
  { id: "parsing", zh: "归档与长对话", en: "Archives and long conversations", open: false,
    keys: [...archiveProductQuotas] },
  { id: "transfers", zh: "插件、追加与附件下载", en: "Extension, append and attachment downloads", open: false,
    keys: ["plugin_size_mb", "append_size_mb", "attachment_queue_count", "attachment_batch_count", "attachment_batch_mb", "append_legacy_indexes", "append_ranges", "append_decision_kib"] },
  { id: "formats", zh: "高级：解压与格式安全", en: "Advanced: decompression and format safety", open: false,
    keys: ["bundle_ratio", "bundle_depth", "archive_catalog_mb", "archive_catalog_links", "canonical_line_mb", "canonical_depth", "canonical_ratio", "draft_line_mb", "spool_record_mb"] },
  { id: "reading", zh: "编辑与个人清单", en: "Editing and personal collections", open: false,
    keys: ["content_request_mb", "message_edit_chars", "annotation_chars", "notebook_block_chars", "notebook_blocks", "saved_search_count", "reading_list_count", "offline_checklist_count", "offline_checklist_targets", "support_message_chars", "conversation_tag_count", "export_preset_count", "batch_action_count"] },
  { id: "sharing", zh: "导出与分享", en: "Export and sharing", open: false,
    keys: ["context_part_mb", "export_batch_count", "export_selected_count", "share_selected_count", "frozen_share_messages", "frozen_share_headings", "frozen_share_blocks", "frozen_share_mb"] },
  { id: "offline", zh: "离线下载包", en: "Offline packages", open: false,
    keys: ["offline_compressed_mb", "offline_expanded_mb", "offline_entry_mb"] },
  { id: "skills", zh: "Skill 文件", en: "Skill files", open: false,
    keys: ["skill_text_kib", "skill_upload_mb", "skill_expanded_mb", "skill_member_mb", "skill_members"] },
  { id: "devices", zh: "插件设备与授权", en: "Extension devices and grants", open: false,
    keys: ["extension_devices", "extension_grant_days"] },
  { id: "background", zh: "后台任务", en: "Background tasks", open: false,
    keys: ["background_tasks"] },
] satisfies {id: string; zh: string; en: string; open: boolean; keys: QuotaName[]}[];
export type QuotaInstanceName = (typeof quotaFields)[number][1];
export type DeploymentBounds = {
  ordinary_file_mb: number;
  ordinary_session_mb: number;
  legacy_append_indexes?: number;
  context_part_mb?: number;
  append_ranges?: number;
  append_decision_kib?: number;
  extension_chunk_mib?: number;
  canonical_messages?: number;
  canonical_line_mib?: number;
  canonical_depth?: number;
  canonical_ratio?: number;
  gateway_mb: number;
  attachment_mb: number;
  bundle_compressed_mib?: number;
  bundle_expanded_mib?: number;
  bundle_object_mib?: number;
  bundle_entries?: number;
  bundle_objects?: number;
  compression_ratio?: number;
  path_depth?: number;
  worker_queue?: number;
  memory_reserve_mib?: number;
};

// Capacity replaces only the per-operation import/export business limits.
// Independent sharing, retention and archive safety controls remain visible.
export function visibleQuotaGroups(capacity: boolean) {
  if (!capacity) return quotaGroups;
  return quotaGroups.filter(g => !["upload", "parsing", "transfers", "offline"].includes(g.id)).map(group => ({
    ...group, keys: group.keys.filter(name => group.id === "formats"
      ? ["bundle_ratio", "bundle_depth", "canonical_depth", "canonical_ratio"].includes(name)
      : !["bundle_compressed_mb", "export_batch_count", "export_selected_count"].includes(name)),
  }));
}
