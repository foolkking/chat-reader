import { quotaFields } from "./quota-fields";

export const fields = [
  ["allow_share_links", "允许创建分享链接", "Allow new share links"],
  ["allow_public_share", "允许公开分享", "Allow public sharing"],
  ["allow_share_password", "允许分享密码", "Allow share passwords"],
  ["allow_user_skills", "允许用户 Skill", "Allow user Skills"],
  ["allow_skill_import", "允许导入 Skill", "Allow Skill import"],
  ["allow_user_import", "允许用户导入", "Allow user import"],
] as const;
export const labels = [...fields, ...quotaFields.map(([, key, cn, en]) =>
  key === "maximum_background_tasks"
    ? [key, "全站同时运行的后台任务", "Concurrent background tasks across the site"] as const
    : [key, cn, en] as const),
  ["storage_quota_enabled", "按账户容量管理", "Account storage policy"],
  ["maximum_storage_bytes", "每用户存储上限（B）", "Storage per account (B)"],
  ["maximum_import_size_mb", "单文件导入上限（MiB）", "Import limit per file (MiB)"],
  ["maximum_merge_message_count", "合并消息上限", "Merge message limit"],
  ["export_retention_minutes", "保留时间（分钟）", "Keep for (minutes)"],
  ["export_release_on_close", "关闭导出面板后提前清理", "Release when the export panel closes"],
] as const;
