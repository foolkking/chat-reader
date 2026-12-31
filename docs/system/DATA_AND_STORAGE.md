# 数据与持久化

<a id="attachment-audit"></a>
## 附件引用巡检和修复

开发版保留现有两个运维脚本。`scripts/attachment_integrity_report.py` 默认只给出汇总和是否完整的标记，显式指定单个对话才列出定位标识。巡检分开读取版本、渲染块和引用，按相同次序合并，每个游标按 128 行取数。保留该对话的附件标识集合和当前版本的块、引用。单个大版本或大量问题明细仍需要相应内存。巡检期间对话修订变化或有无法对齐的行时须重新巡检。历史版的引用不会获得当前阅读、节选分享或复制权限。

`scripts/repair_attachment_references.py` 只在同一对话内，按来源标识唯一映射到已有可用附件。重名、文件次序和其他账户的同哈希对象都不能用作匹配依据。扫描不允许、对象已删除、来源有歧义、当前版本缺失或归属不符时停止。修复确认绑定受影响的消息、版本、正文、来源、目标附件和对象摘要。升级后重新预演，原位编辑后也须重新确认。提交锁住对话和输入，更新受影响的当前版本和检索投影，保留旧正文与批注。引用巡检只验证记录关系，物理文件和字节摘要由存储校验负责。见[隔离验证及代价](../execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-audit)。

<a id="version-projection"></a>
## 消息正文、渲染块与重建

开发版沿用 `0074`。`message_versions.display_text` 保存每个版本的 Markdown。保留版本链、当前指针、检索文本、正文哈希和附件出现记录。新建、编辑、原位替换和重建与已有流式导入使用相同布局，完整块写入 `render_blocks`，版本内 `blocks` 写空数组。老记录的嵌入块仍可读，不执行全库回填。消息详情、编辑响应与显式要块的兼容窗口可从同一次查询已取的原始行组装嵌入视图。完整轮次、分享和离线读取以 `render_blocks` 为准。

重建先固定版本编号和正文 UTF-8 长度，每条 24 字节，超过 64 KiB 转入临时文件。按最多 50 个版本和 512 KiB 正文分批，单个更大的版本独立处理。块按最多 128 行或约 512 KiB 纯文本刷新，单块仍可超过该值。以上是批量目标，处理单个大版本仍需相应内存。版本和块序号未变时保留块标识，修正内容变化、补缺、移除多出的尾部。原来就缺失的块无法找回旧标识。检索文本与 Markdown 完全相同时原样保留，归档恢复涉及附件改写时重新从目标正文派生。批次提交之间检查对话是否仍有效。单事务调用由调用方统一提交或回滚。

本次未调整灾备白名单、压缩算法、索引或数据库结构。回退程序时保留现有数据和迁移头，原程序可以读取流式布局。见[重建、跨版本读回及空间比较](../execution/DEEP_OPTIMIZATION_2026-12-30.md#storage-write)。

## 共享对象审计 — 2026-11-01（4b4f34f 已发布）

local asset storage 的引用集合包括 `AssetObject`、`ContextMemberObject`
和 `SkillFileObject`，不是只有附件。审计逐项核验 storage key、存在性、
大小和可选 SHA256；不能把整个 `context` 或 `skills` 目录排除后称作完整。
引用扫描截断、非法路径、符号链接或目录遍历失败会令覆盖不完整，并撤回
本次 `ORPHAN_ASSET_FILE` 分类。`orphan_classification_safe` 只说明完整分类
且没有其他完整性问题，不是删除授权；命令本身始终只读。

离线更新先检查本次 changed scope 的 Context 和所选附件，再写正文；最终读取/
流式 SHA256 检查仍保留。任务仅返回有界错误码及 owner 范围的受影响对话，
不返回物理路径。依赖缺失时保留旧本机副本，不伪造成功或静默省略 Context。
相同内容的 Context 重试也必须验证物理对象，缺失不能作为已成功的幂等重试。
包 v1/v2/v3、Dexie v2、canonical 元数据和迁移链不变。

生产 12 个 Context 文件的无覆盖恢复后，精确 `4b4f34f` 已通过完整 CI 与发布。
新版只读审计核验 358 个附件对象、12 个 Context 对象，370 项哈希均通过且零问题。
新停写五组件备份 `chat-reader-20261101T032819Z` 已校验并独立复核；修复前备份
仍不等于独立修复后恢复点，原保留件和独立副本继续保留。用户侧完整离线包下载、
隔离恢复演练仍未宣称完成，见 `PROJECT_STATE.md` 和本轮发布记录。

## 累计功能补齐 — 2026-10-30（已发布）

生产已随 `127eae5` 升级 `0056 → 0057 → 0058`，单一 head 为 0058；
下述首批 0056 是历史发布检查点。

| 数据 | 生命周期与兼容边界 |
| --- | --- |
| `reading_content_baselines` / `reading_content_baseline_messages`（0057） | 当前账户显式记录活跃消息身份，上限 100,000；打开／滚动／恢复不提交。只计算新增身份，旧消息编辑不算新增、已删除消息不计。无基线返回 unknown，不伪造 0；账户配置／对话／消息硬删除外键级联。 |
| `conversation-tag` 配置 | 每账户最多 100 标签，名称 1–40 字符、NFC 保存、NFKC/casefold 防同名，每标签最多 2,000 个当前 owner 对话。CAS 管理；取消最后一个成员仍保留标签，删标签不删对话。变更原／新成员的 offline revision，防止旧标签包被当作最新。 |
| `shares.content_mode` / `share_snapshots`（0058） | 旧 Share 默认 `live`，数据库保留默认值兼容旧应用写入；显式 `frozen` 保存授权完整正文／blocks／目录／可选对话说明。限制 5,000 消息、5,000 标题、50,000 blocks、24 MiB；SQL 先限制正文体积，序列化总量再次校验，不截断。 |

冻结暂不支持附件、批注、笔记或访客导出，创建及预览均拒绝不支持选项。
每次公开读取仍核验密码／管理员策略／到期／撤销；内容范围不可修改，标题、
链接说明和访问设置仍可修改。撤销立即删快照，过期后 worker 有界清除；
清理与设置修改用 Share 行锁串行。已回收快照不能延长有效期复活，必须新建。
Share／来源硬删除级联清理。普通源消息编辑／删除不改已有冻结内容。

服务器配置、基线及快照随 PostgreSQL 运维备份，不新增 `.cr` 便携合同。
离线包 v3 只新增可选 `tags: string[]` 名称快照，客户端只读；v1/v2/v3 与
Dexie v2 不变，旧包无 tags 保留已有本机快照；删除副本清除对应快照。
应用回退保留 0057/0058 附加数据，禁止自动 downgrade 丢弃内容。
旧应用不理解 frozen，回退前必须停写并确认没有 frozen Share 行；
存在时保持停写并前向恢复，不得让旧代码将其当作 live 返回。

## 两轮 Web 功能数据 — 2026-10-30（已发布）

源码和生产 schema 均为单一迁移链 `20261022_0053 → 20261029_0054 →
20261030_0055 → 20261030_0056`，当前生产 head 为 `20261030_0056`。

| 新表 | 真值／生命周期 |
| --- | --- |
| `conversation_split_receipts`（0054） | 源对话／请求键与摘要、小型结果；源对话硬删除级联，不能在未知写结果仍待恢复时自动删回执。 |
| `user_feature_entries`（0055） | subject／collection 的严格值与 CAS revision；FK 到 `user_preferences.subject_key`，账户配置删除时级联。保存搜索、导出预设、离线常备清单各最多 20，待读最多 500，同对话成员写入防重。 |
| `offline_package_leases`（0056） | storage URI／随机 lease ID、过期时间及 expiry 索引；仅短期传输围栏，无正文。90 秒有效、15 秒续期、响应结束释放；崩溃遗留到期后不保护文件。 |

三个表已随生产 PostgreSQL 停写备份；配置条目未加入个人／系统便携 `.cr` 或
客户端离线包，跨设备使用同账户服务器值，不声称归档导入会迁移这些配置。
应用回退保留附加表；downgrade 会删除新配置／回执／传输围栏，不是自动回滚
步骤，须另行授权、确认无下载／未知结果并独立备份。canonical 对话／版本、旧
Share URL、offline package v1/v2/v3、Dexie v2 及已存本机数据不改。

## 迁移源码历史检查点 — 2026-10-29

当时生产 schema 为单一 head `20261022_0053`；该检查点的本地源码另增
`20261029_0054` `conversation_split_receipts`。该表以源 conversation 和
幂等键为复合主键，只保存规范化请求摘要及小型拆分结果回执，不保存消息正文；
源 conversation 硬删除时外键级联清除。它随 canonical PostgreSQL 备份，
不纳入可移植 `.cr` 数据或客户端离线包。

新 API 分离幂等路径，允许先升级 schema、再启用新客户端；旧镜像对此路径返回 404，
不会忽略幂等键后继续写入。源码迁移未经 Alembic 运行、CI、备份或发布验证；
回滚时优先保留附加表。只有在确认不再需要任何重试回执且经独立审批／备份后才能
downgrade 删除该表。`PROJECT_STATE.md` 记录当前生产事实。

Current 2026-10-06 production uses single head `20261006_0048`. ExportArtifact
stores the pinned retention policy and reclamation state; `export_artifact_leases`
coordinates short usage, claims and active downloads. Existing deadlines survive
migration. Canonical data, restore inputs, Skill/Continuation objects and Offline
copies are outside automatic export reclamation. See the
[Artifact Lifecycle Contract](ARTIFACT_LIFECYCLE_CONTRACT.md) and
[current release evidence](../execution/DEPLOYMENT_EXPORT_RETENTION_2026-10-06.md).
Support requests and bounded account grants from `0047` are deployed. Older dated
checkpoints below preserve historical schema values; PROJECT_STATE owns current state.

2026-10-02 已部署归档更新：系统 `.cr v5` 增加无凭据身份和新实例归属恢复，保留 v4 显式映射兼容；可选 `configuration_version: 1` 保存格式/规则授权、发布与撤回、偏好、既有 Skill 和功能/访问策略。旧 v5 无配置扩展仍可读取。个人归档已有序列化、完整预检、新增恢复、任务和设置界面。导出在发布前完成全图预检和容量自检，过高压缩率条目有界重打包。`20261001_0041` 保存账户/摘要幂等 receipt。`20261002_0042` 为当前唯一 head，增加按预检任务和来源身份保存的归属草稿，目标用户删除时关联置空。系统预检、归属确认和恢复沿用 worker；完整边界见 [Data Archive Contract](DATA_ARCHIVE_CONTRACT.md)。已于2026-10-02随ad223cd部署。

## Account migration checkpoint (2026-09-01, historical)

At this checkpoint the working-tree head was `20260901_0031`; it was applied
in a subsequent release. Current deployed head is `20261002_0042`. Migrations `0030` and `0031` add `users`, account access/invitation/reset
tables, auth rate limits, and owner columns on private conversation, project,
import, job, learned-profile and content-cleanup records. Existing account-
scoped subject keys are backfilled from `local:default` to the migrated admin
UUID; new authenticated requests use the UUID directly. The administrator
deployment reconciliation stores only a nullable HMAC-derived configuration
digest; plaintext deployment credentials remain outside PostgreSQL.

The canonical archive remains PostgreSQL-backed. User Skill content is plain
text configuration, excluded from conversation/search/Share/Offline catalogs.
Offline Dexie packages are namespaced by stable account identity while v1
package reads remain compatible. No plaintext password, session token, or
secret is stored in repository documentation.

最后核验：2026-08-05

## PostgreSQL

当前源码增加 Adaptive Import 的 Profile、Revision、InputGroup 与 StructureFamily 持久化，以及 Content Cleanup 的规则、扫描、occurrence 审查、每次扫描的规则 revision 快照和 versioned detection evidence 持久化；Alembic 单一 head 为 `20260823_0028`。规则库可主动启动低优先级 `BATCH / ALL_ACTIVE` 审查，覆盖项目内与未分类活动对话并排除归档对话。生产部署后必须执行 `alembic current` 核对该 head。

| 领域 | 表 |
| --- | --- |
| canonical | `conversations`, `messages`, `message_versions`, `render_blocks`, `headings`, `conversation_events` |
| 导入与来源 | `imports`, `source_artifacts`, `source_message_refs`, `background_jobs` |
| 组织与阅读 | `projects`, `project_conversations`, `reading_positions`, `recent_items`, `user_preferences` |
| 搜索 | `search_documents` |
| 批注 | `conversation_annotations`, `conversation_notebooks`, `annotation_sync_receipts` |
| 分享/文件 | `shares`, `export_artifacts`, `offline_package_artifacts`, `asset_objects`, `attachments`, `message_version_attachments`, `asset_derivatives`, `asset_object_leases`, `attachment_upload_sessions`, `attachment_upload_items` |
| Content Cleanup | `content_cleanup_rules`, `content_cleanup_rule_revisions`, `content_cleanup_scans`, `content_cleanup_scan_rules`, `content_cleanup_scan_targets`, `content_cleanup_occurrences` |
| Operational liveness | `worker_runtime_states` (single-worker heartbeat/state only; no payload or task ID) |
| Authentication | `auth_principals`, `auth_sessions`, `auth_login_throttles` (single-owner credential hash, opaque-session digest and bounded throttle only; no plaintext password or token) |

## Canonical 关系

```text
Conversation
├── Message -> immutable MessageVersion -> RenderBlock
├── Heading / SearchDocument / ConversationEvent
├── ProjectConversation -> Project
├── ReadingPosition / RecentItem / Share
└── ConversationAnnotation / ConversationNotebook
```

附件关系为 `AssetObject -> Attachment(conversation_id) -> MessageVersionAttachment occurrence`。一个物理对象可被多个对话级 Attachment 复用，但 Attachment 不跨对话引用；Occurrence 有独立 ID、`occurrence_key` 和 `placement=inline|after_message`，同一 Attachment 可在同一版本出现多次。上传 session/item 是有期限的暂存数据，不是 canonical Attachment，也不是用户可见回收站。

消息保存路径使用 `idx_attachments_conversation_id_id` 与 `idx_message_versions_message_created_at` 批量校验和版本查询；occurrence 写入使用现有 version/display-order 与 attachment 索引。上传项提升与消息版本事务分离，保存不会移动或重新读取物理附件对象。

- `Message.current_version_id` 指向当前不可变版本；编辑/恢复不覆盖旧版本。
- `MessageVersion.display_text` 继续存储唯一 Markdown 正文；服务层以 `display_markdown` 表达其语义，并记录 normalizer/parser/block/search builder 版本。
- RenderBlock 是正式阅读 read model；分页 range 仍兼容，但主 Reader 按完整轮次批量读取。
- SearchDocument 是可重建派生数据，覆盖 title/message/heading/code/annotation。
- `user_preferences` 包括主题、语言、宽度、Markdown 间距、15-22px 字号、TOC 和列表排序。

## 服务器文件存储

| 配置 | 内容 | Compose volume |
| --- | --- | --- |
| `IMPORT_STORAGE_DIR` | source artifacts 与受控 ImportDraft JSONL | `import-storage` |
| `EXPORT_STORAGE_DIR` | Markdown/JSON/`.cr` artifacts | `export-storage` |
| `OFFLINE_STORAGE_DIR` | `.crpkg` offline artifacts | `offline-storage` |
| `ASSET_STORAGE_DIR` | quarantine/original/derivative attachment objects | `asset-storage` |

数据库只保存 metadata 和受控相对路径；服务必须验证 resolved path 位于对应 root。ImportDraft 记录 SHA-256、统计和到期时间，Commit 校验路径、统计和到期后读取同一文件。导入目录可能含用户私密正文，不进入文档整理、截图或普通源码归档。

## Dexie

数据库 `chat-reader-offline-library` 当前 version 2，保留 version 1 数据读取。

| Store | 内容 |
| --- | --- |
| `conversations` | 本地元数据、revision、Project context |
| `messages`, `blocks`, `headings` | 当前 Reader 正文与 TOC |
| `searchDocuments` | 离线搜索输入 |
| `annotations`, `notebooks` | 本地批注、精选笔记和冲突副本 |
| `readingPositions` | 本浏览器稳定位置 |
| `packages` | 下载 scope/revision/大小/时间 |
| `outbox` | 待同步批注/notebook operations |
| `settings` | Library 和同步元数据 |
| `attachments` | Offline v3 attachment metadata and message/version relation |

offline package 写格式为 v3 `conversation-delta`，客户端兼容读 v1/v2/v3。请求字段 `asset_mode` 支持 `none|small|all`；策略允许的 `scanner_disabled` 对象可随包进入 Cache Storage，但状态原样保留，不能解释为 clean。数据库 transaction 失败会回滚新增缓存；删除本地会话同时删除对应 metadata 和 Blob。请求提交 `known_revisions`；变化 conversation 在单个 transaction 中原子替换，pending 用户数据覆盖包内副本，本地较新的 reading position 不被服务器初始化值覆盖。

## Cache API 与 StorageManager

- Library shell 使用 metadata、staging revision 和 active revision cache；全部必要资源通过后才激活。
- 更新失败保留旧 active shell；普通 API/管理页面不进入 Library fallback。
- `navigator.storage.persist()/estimate()` 只表达浏览器配额/持久化状态，不是服务器授权。
- 清除站点数据会删除 Cache、IndexedDB 和 localStorage，但不删除 PostgreSQL canonical 数据。

## 兼容边界

- `.cr` archive 和 offline `.crpkg` 是不同协议，即使版本号相同也不可互换。
- CanJSON v2 是轻量 JSONL 交换投影，Markdown v2 是人类阅读投影；两者都不替代 `.cr` 的完整数据库级恢复。
- ReadingPosition 不增加数据库列；`anchor_data` 的 `block-relative-v2` 扩展 block/version/order/ratio 信息并兼容读取 v1。
- Share token/URL、PostgreSQL 数据、Dexie version 1、本地阅读位置和 v1 offline package 读取均是当前兼容边界。
- 新 migration 必须保持单一 head；不要用删除 volume 或重建浏览器库处理普通 schema/revision 问题。
