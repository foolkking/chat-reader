# 管理员额度合同

2026-12-07 已核对生产 API/worker、59 项系统及账户字段、普通文件和合并字段、
受控上传网关与只读有效政策。[交付证据及真实账号未验收边界](../evidence/admin-quotas-2026-12-06/production.json)。

入口为设置 → 管理 → 功能与默认值。普通单文件与合并保持原位置，其他额度按导入与附件、编辑与个人清单、导出与分享、归档与格式解析、Skill、设备授权分组。账户调整复用同一组字段，不新增管理入口。

## 优先级与边界

- 系统值由 `InstanceFeaturePolicy` 保存；`UserLimitOverride` 非空值覆盖系统值，可高于或低于系统值。账户 `null` 才是继承，`0` 不是继承。
- 标有「0 为不限」的字段没有额外业务额度。普通单文件和普通批次总量独立执行；取消单文件额度不自动取消批次额度。
- 系统追加/插件上传的 `-1` 继承普通单文件，`0` 不设业务额度；账户对应字段留空继承系统，不能填写 `-1`。
- 解析预算、压缩比、结构深度、Skill 和授权期限保持正数，但均可在管理页和账户覆盖中调整。提高上传额度不会暗中提高解压预算；它们是两个有明确标签的独立设置。
- 上传所有者、授权、路径穿越、哈希/格式/来源完整性、真实磁盘和内存准入、取消及租约校验不因额度放宽而取消。内存不足/磁盘不足是可重试的资源状态，不伪装成固定大小超限。
- `2147483647` 是数据库整数字段的可表示边界，不是已验证上传大小。浏览器测试保存 20 GiB 额度不代表实际传输了 20 GiB。
- 后台并发额度 0 表示不另加账户限制，不突破当前两个执行槽或硬件准入；1 串行、2 双槽。Context 每包大小默认 480 MB（十进制）。详见[执行与分包合同](INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md)。

<a id="plugin-assets"></a>
## 插件对话包的附件

设备上传、分块续传和选择消息导入共用以下规则。额度按导入所有者计算，后台分析和提交分别读取当时的生效值。

| 检查对象 | 设置 → 管理 → 功能与默认值 |
| --- | --- |
| 插件上传的整个包 | 「插件分块上传」控制传输大小，系统值 `-1` 继承普通单文件 |
| `reader-chat-v1` 清单中声明的单个附件 | 「单个附件」控制附件字节数，`0` 不设单附件业务额度 |
| `conversation.md`、`reader/source.jsonl`、`manifest.json` | 「归档单对象」继续生效，清单还受目录元数据预算约束 |
| 整个归档，包括每个附件 | 展开总量、条目数、压缩比、路径及资源准入继续生效 |

服务器必须保有已认证设备的上传记录，并验证包头、文件集合、消息引用和附件摘要链。文件后缀及 `assets/` 路径不能单独决定配额。附件作为文件流写入隔离区，核对来源摘要、长度和扫描策略，ZIP 附件不递归解包。手工导入的 ZIP（包括同样的 Reader 包）、Context 和 `.cr` 仍执行各自的归档限制。

## 实际执行点

普通 multipart 在落盘过程中按当前账户文件数、单文件和总量中止超额接收；创建任务前再次核对，避免传输期间设置变化。`0` 文件数不再被 Starlette 的 1,000 文件默认值覆盖。固定目标追加保留独立额度；修改来源、旧插件及分块插件使用各自原请求的额度，不退回环境变量。

解析的现有 `get_settings()` 由请求/任务局部 ContextVar 适配为当前所有者预算；不修改进程全局配置。后台分析、写入及导出任务重新读取账户政策，彼此不串用额度。正文 Markdown 原先硬编码的 1 MiB 单条限制亦成为显式设置。完整性失败仍保留原件，不截断正文。

附件对象写入中 `None` 表示不设单文件业务额度，不再将 `0` 当成零字节。Skill 与 legacy 内存型上传按块读取，并在实际大内存处理前做资源准入。清单创建、编辑、标注、批量操作、固定分享和导出选择均从有效政策读值。

Nginx 配套配置对后端鉴权的上传及内容写入路径取消旧静态上限，并补齐来源替换及旧插件路径。内容 JSON 请求由管理员 content_request_mb 在鉴权后流式计数；身份/纯控制请求仍有传输安全预算。身份字段长度、分页响应大小、预览/搜索摘要长度、图表/表格编辑工作集和单进程内存保护不属于保存额度，本轮未移除，不宣称可关闭完整性或资源保护。

## 字段表

普通单文件：`maximum_import_size_mb` / `import_size_mb`，0 不限；合并消息数：`maximum_merge_message_count` / `merge_message_count`，0 不限。其余如下。单位在界面标签中展示。

| 账户字段 | 系统字段 | 最小值 | 新实例默认值 |
| --- | --- | ---: | ---: |
| `background_tasks` | `maximum_background_tasks` | 0 | 2 |
| `context_part_mb` | `maximum_context_part_mb` | 1 | 480 |
| `append_legacy_indexes` | `maximum_append_legacy_indexes` | 1 | 250 |
| `append_ranges` | `maximum_append_ranges` | 1 | 4096 |
| `append_decision_kib` | `maximum_append_decision_kib` | 1 | 256 |
| `markdown_message_mb` | `maximum_markdown_message_mb` | 1 | 1 |
| `offline_compressed_mb` | `maximum_offline_compressed_mb` | 1 | 512 |
| `offline_expanded_mb` | `maximum_offline_expanded_mb` | 1 | 512 |
| `offline_entry_mb` | `maximum_offline_entry_mb` | 1 | 256 |
| `offline_checklist_targets` | `maximum_offline_checklist_targets` | 0 | 50 |
| `support_message_chars` | `maximum_support_message_chars` | 0 | 20000 |
| `attachment_queue_count` | `maximum_attachment_queue_count` | 0 | 100 |
| `archive_catalog_mb` | `maximum_archive_catalog_mb` | 1 | 8 |
| `archive_catalog_links` | `maximum_archive_catalog_links` | 1 | 32768 |
| `spool_record_mb` | `maximum_spool_record_mb` | 1 | 16 |
| `content_request_mb` | `maximum_content_request_mb` | 0 | 60 |
| `draft_line_mb` | `maximum_draft_line_mb` | 1 | 1000 |
| `share_selected_count` | `maximum_share_selected_count` | 0 | 10000 |
| `batch_action_count` | `maximum_batch_action_count` | 0 | 10000 |
| `notebook_blocks` | `maximum_notebook_blocks` | 0 | 5000 |
| `notebook_block_chars` | `maximum_notebook_block_chars` | 0 | 50000 |
| `annotation_chars` | `maximum_annotation_chars` | 0 | 20000 |
| `skill_members` | `maximum_skill_members` | 1 | 256 |
| `skill_member_mb` | `maximum_skill_member_mb` | 1 | 8 |
| `skill_expanded_mb` | `maximum_skill_expanded_mb` | 1 | 32 |
| `skill_upload_mb` | `maximum_skill_upload_mb` | 1 | 16 |
| `skill_text_kib` | `maximum_skill_text_kib` | 1 | 512 |
| `canonical_ratio` | `maximum_canonical_ratio` | 1 | 200 |
| `canonical_depth` | `maximum_canonical_depth` | 1 | 64 |
| `canonical_line_mb` | `maximum_canonical_line_mb` | 1 | 32 |
| `canonical_messages` | `maximum_canonical_messages` | 1 | 100000 |
| `bundle_depth` | `maximum_bundle_depth` | 1 | 4 |
| `bundle_ratio` | `maximum_bundle_ratio` | 1 | 100 |
| `bundle_objects` | `maximum_bundle_objects` | 1 | 2000 |
| `bundle_entries` | `maximum_bundle_entries` | 1 | 5000 |
| `bundle_object_mb` | `maximum_bundle_object_mb` | 1 | 256 |
| `bundle_expanded_mb` | `maximum_bundle_expanded_mb` | 1 | 2048 |
| `bundle_compressed_mb` | `maximum_bundle_compressed_mb` | 1 | 512 |
| `frozen_share_mb` | `maximum_frozen_share_mb` | 0 | 24 |
| `frozen_share_blocks` | `maximum_frozen_share_blocks` | 0 | 50000 |
| `frozen_share_headings` | `maximum_frozen_share_headings` | 0 | 5000 |
| `frozen_share_messages` | `maximum_frozen_share_messages` | 0 | 5000 |
| `conversation_tag_count` | `maximum_conversation_tag_count` | 0 | 100 |
| `offline_checklist_count` | `maximum_offline_checklist_count` | 0 | 20 |
| `reading_list_count` | `maximum_reading_list_count` | 0 | 500 |
| `export_preset_count` | `maximum_export_preset_count` | 0 | 20 |
| `saved_search_count` | `maximum_saved_search_count` | 0 | 20 |
| `message_edit_chars` | `maximum_message_edit_chars` | 0 | 200000 |
| `import_files` | `maximum_import_files` | 0 | 500 |
| `append_size_mb` | `maximum_append_size_mb` | -1 | 0 |
| `plugin_size_mb` | `maximum_plugin_size_mb` | -1 | -1 |
| `import_total_mb` | `maximum_import_total_mb` | 0 | 0 |
| `attachment_size_mb` | `maximum_attachment_size_mb` | 0 | 0 |
| `attachment_batch_count` | `maximum_attachment_batch_count` | 0 | 500 |
| `attachment_batch_mb` | `maximum_attachment_batch_mb` | 0 | 2048 |
| `export_batch_count` | `maximum_export_batch_count` | 0 | 5000 |
| `export_selected_count` | `maximum_export_selected_count` | 0 | 100000 |
| `extension_devices` | `maximum_extension_devices` | 0 | 32 |
| `extension_grant_days` | `extension_grant_days` | 1 | 30 |

## 升级与发布

Alembic 单一 head `20261207_0070`（0068 额度、0069 Context 分包、0070 并发账户政策），前置 `20261130_0067`。迁移将原追加 `-1` 的环境相关含义物化一次，保留旧显式账户追加选择；已有解析环境设置物化到新增实例字段。之后环境不再是隐藏上限。单文件账户数据库检查放宽至 int32。

降级遇到旧版无法表示的账户额度、新字段的非默认设置或账户覆盖时明确拒绝，不截断或默默丢弃。需先人工恢复兼容政策，或使用完整升级前镜像和数据集回滚。

API、worker、Web 必须同版，部署前备份并恢复验证；部署还需安装本仓库 Nginx 上传路由，`nginx -t` 后 reload。只发 Web 或只改管理员输入不能解决旧网关拦截。生产保留当前服务加一套已验证升级前镜像/数据，不以本地测试替代上线证明。

验证与保留失败见 [本地整改记录](../evidence/admin-quotas-2026-12-06/README.md)。
