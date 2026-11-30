// Account names, labels and units follow the server policy contract. Negative values never mean unlimited.
export const quotaFields = [
  [
    "import_files",
    "maximum_import_files",
    "每批来源文件数",
    "Files per import",
    0,
    1000,
    500,
  ],
  [
    "append_size_mb",
    "maximum_append_size_mb",
    "网页固定目标追加（MiB）",
    "Web append per file (MiB)",
    -1,
    2147483647,
    -1,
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
    10240,
    0,
  ],
  [
    "attachment_size_mb",
    "maximum_attachment_size_mb",
    "单个附件（MiB）",
    "Per attachment (MiB)",
    0,
    10240,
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
export type QuotaInstanceName = (typeof quotaFields)[number][1];
export type DeploymentBounds = {
  ordinary_file_mb: number;
  ordinary_session_mb: number;
  legacy_append_indexes?: number;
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
