# API 参考

<a id="attachment-batch-delivery"></a>
## 批量下载附件

`POST /api/conversations/{cid}/attachment-downloads` 接收不重复的 `attachment_ids`。ZIP 按首次请求的顺序写入，网页按勾选顺序发送。同名文件中，最先选中的文件保留原名。同一个 `Idempotency-Key` 再次提交相同附件集合时，即使顺序变化也复用原任务和原顺序。增减附件或更换对话需使用新键，沿用旧键会返回 409。返回 202 后，通过任务状态确认完成，再访问结果中的下载地址。

附件数量受当前账户的有效策略约束。查询按 500 个标识分批，不限制选择总数。打包前、每次读取和发布前都会核对附件及对象状态，下载时再核权限。PostgreSQL 监督执行时，任务进度快照最多每秒写入一次。每项仍报告业务进展，最终状态单独提交。若附件已隔离，重新下载原有结果也会被拒绝。

- `GET /api/tasks/active` 在导入成功后显示仍归当前账户所有且未删除的对话，主对话优先。原件清理回执与 `result.conversation_ids` 可以同时存在。列表不再显示已完成导入对应的分析操作，`GET /api/tasks/{job_id}` 仍可查询原分析回执。见[任务保留合同](system/RETENTION_CONTRACT.md#re-entry-contract)。

- [核心数据差分备份](system/CORE_BACKUP.md) · 仅根管理员 GET /api/admin/core-backup 读取状态，POST 同路径请求备份（202；未启用 409，心跳过期 503）。不接收路径、密钥或命令。

## 当前对话末尾追加（2026-12-03 候选）

`POST /api/conversations/{cid}/append-imports/from-conversation`：
Reader 会话鉴权，UUID `Idempotency-Key`；body `{source, artifact}`。
`cid` 固定为当前主体，source 为另一个本人活动对话；artifact 必须是该来源
本人已完成、未过期的全对话含附件 Context 导出。
返回 `{id}`，仅暂存/分析，不批准写入；复用原 append review/confirm。
同键原回执可在导出过期后读回，不重复追加。旧文件入口不变。
[弹窗、安全及测试](evidence/markdown-light-2026-12-03/context-append.md)。

## 插件导入项目确认（2026-11-26 工作树，未部署）

- 设备仍通过 `GET /api/extension/v1/projects` 读取本账号活动项目；没有对应的设备创建接口。`capabilities.web_import_project` 表示此实例提供已登录 Web 确认页。
- `POST /api/extension-devices/import-project` 是 **Reader 同源 Web 会话** 的操作。请求仅含 `expected_user_id`、`device_id`、`name`（去首尾空白，1–120 字符）。重新核对 Web 会话以及同账号、未过期、已兑换的设备，按 Reader 现有项目顺序锁复用同名活动项目或创建一个，返回 `{id, client}`。归档／默认重名 409；不匹配账号或无有效设备 403。仅返回项目，不提交导入。[用户流程](system/BROWSER_EXTENSION.md#core-remediation-candidate)

## 用户任务中断恢复 — 2026-11-13（本地，未部署）

- `/api/tasks/{id}/cancel`的独立执行快路仍检查原取消能力。正在受监督执行的导出、
  附件批量下载和离线生成可取消；账户删除、派生维护/回填等原不可取消任务
  仍409。Root的显式管理员中断是另一条已审计入口，不扩大owner取消权限。
- `source_disposition`请求体仅适用于`adaptive_import_analysis`，其他类别409。
  `support_notification`在任务详情、重试、取消三个入口均隐藏为404。
- 管理员中断后的批量删除显式重试原任务时，保留有效正整数`next_index`对应的
  已提交成功/失败回执和计数，只处理余下项目；不静默重放或忘记此前失败项。
- 扫描详情及pending读取新增可选`execution_state`、`business_progress_at`、
  `stop_requested_at`，来自同一独立控制投影。canonical仍可能是
  `SCANNING`/`processing`而执行已`stopping`；接受停止不等于执行退出或队列释放。
  这些字段不发送停止/重试，不改变原apply租约恢复。取消后的部分扫描仍不可应用。
- 任务和扫描UI以独立`stopping`确认停止请求，等待退出期间只提供结果核对；
  失败读取保留恢复入口，不自动重发取消或重试。没有新增migration或包格式。
  详见[执行合同](system/OBSERVABILITY_CONTRACT.md)、
  [扫描合同](system/CONTENT_CLEANUP_CONTRACT.md#scan-execution-and-cancellation-local-2026-10-08)
  和[保留语义](system/RETENTION_CONTRACT.md)。

## 管理员执行处理 — 2026-11-12（本地，未部署）

- `GET /api/admin/runtime-execution`：Root按需读取`current`、`last_stop`、
  `untracked`，最多一个当前执行和本人最后一条停止回执。不是任务全文列表。
- `GET /api/admin/runtime-execution/result`：参数`task_kind=job|import`、
  `task_id`、`execution_token`、`attempt`；只读核对原执行，不发送停止或重试。
- `POST /api/admin/runtime-execution/stop`：body只接受上述四字段；禁止附加
  discard等参数。执行身份/代次变化409 `TASK_EXECUTION_CHANGED`；
  提交或响应不确定503 `TASK_STOP_UNCONFIRMED`，下一步为只读核对。
  读服务不可用503 `TASK_EXECUTION_UNAVAILABLE`。普通账户404，未登录401。
- 返回固定`state`、本次canonical状态、所属账户标签、任务类别和时间；
  没有来源路径、正文、payload或原始错误。状态读取不写数据；
  原`runtime-status`聚合合同不增加标识或内容。
- 停止标记与最小审计同事务，锁当前独立控制行而非长事务canonical行；
  已完成业务优先。手动重试可能重用attempt，因此审计同时保存执行开始时间，
  原执行结果不误用新一轮结果。所有响应no-store，不增加migration。

## 源码/上传回执与执行控制 — 2026-11-12（工作区，未部署）

- `MessageVersionRead.source_content_hash`：当前display_text的UTF-8 SHA256，
  与去重用content_hash分离；可选读取字段兼容旧离线包。
- `PATCH /api/messages/{id}`新增可选`operation_id`、`base_content_hash`、
  `editor_revision`。同操作同请求不重复生成版本；同ID不同内容409。
  `replace_current`无可靠基线返回409 `source_baseline_required`；版本或
  精确内容变化返回`source_changed`。初始版本不可覆盖规则不变。
- `GET /api/messages/{id}/save-requests/{operation_id}`：所属账户只读、
  no-store，返回最小版本/修订/源码哈希回执；404 `save_not_confirmed`
  不证明事务已回滚。核对按钮不得另发PATCH；重放PATCH可返回最小回执
  而非完整message，客户端随后只读刷新正文。
- 创建附件会话body可选`request_id`；上传item查询可选`request_id`。
  复用既有UUID主键，同会话目标/文件指纹返回原身份，冲突409。
  GET会话不写过期状态；abandoned条目不暴露为可用上传。
  finalize复用原item身份，提交后响应丢失不要求重新上传。
- 附件错误可携带`code`/`recovery_action`/`line_number`或有界引用位置。
  `attachment_in_use`返回最多10个当前消息/version/occurrence入口；
  `attachment_unavailable`不把外属、隔离或缺失对象伪装成可用。
  行号指向真实引用而非同URI的代码示例。拆分的结构化错误保留原code；
  对话文件列表不将已删除/合并吸收消息算作当前引用，历史版本仍受保全。
- 任务读取新增可选`execution_state`、`business_progress_at`、
  `stop_requested_at`。停止请求与canonical行锁分离，processing可能仍是
  原状态但execution_state=stopping；这不代表已经停止。旧执行未释放时
  重试返回409 `TASK_EXECUTION_STOPPING`。终态canonical结果优先。
- 0061只新增独立执行控制表及`asset_objects.storage_deleted_at`；
  上传请求身份复用原主键，无第二套队列或上传表。Share、普通Markdown、
  `.cr`、offline v1/v2/v3和Dexie v2保持原读兼容。

## 预览提交与读取收尾 — 2026-11-11（工作区）

`POST /api/imports/preview`在数据库COMMIT结果不确定时返回500及
`IMPORT_PREVIEW_UNCONFIRMED`，不删除来源/draft，也不恢复对话或自动重试。
提交前明确拒绝时即使本请求清理又失败，仍保留原状态码与原因。
`.cr`格式/检查与恢复重复策略不变。Web状态读取接受调用者取消，原10秒
上限覆盖完整响应，拒绝另一导入或旧账户的迟到数据。

## 初始上传请求回执 — 2026-11-11（未部署）

`POST /api/adaptive-import/sessions`可选UUID请求头`Idempotency-Key`。
同账户、同标识、同原始有序输入/选项返回原会话（含终态）；不同输入409
`IMPORT_UPLOAD_REQUEST_CONFLICT`，同时尚未确认的请求409
`IMPORT_UPLOAD_REQUEST_PENDING`。后者是待核对，不能当作确定未接收。
旧无请求头调用兼容；既有格式/权限/大小/事务和显式commit边界不变。

`GET /api/adaptive-import/requests/{UUID}`返回
`{"receipt":{"import_id":"…","task_id":"…","status":"…"}}`或`{"receipt":null}`，
`Cache-Control: no-store`，仅本人初始analysis job及仍属本人的导入身份。
无效UUID422；已接收但原导入不可用410 `IMPORT_UPLOAD_RECEIPT_UNAVAILABLE`。
不读取文件、不锁写者、不创建任务；null不证明晚到提交失败。
详见[导入合同](system/ADAPTIVE_IMPORT_CONTRACT.md)。

## 接续写入回执核对 — 2026-11-11（未部署）

新增`GET /api/conversations/{conversation_id}/continuation/returns/by-request/{request_key}`，
返回`{"task":{"task_id":"…","status":"…"}}`或`{"task":null}`，`Cache-Control: no-store`。
先检查当前对话所有权/未删除，再按owner、`context_return`、原幂等键及对话读取，
包含终态；沿用1–128字符key，支持已有带分隔符的编码key。外属/删除对话404，
未登录沿原认证处理，不返回payload、文件路径或原文。
GET不生成任务、不读取/哈希ZIP、不写回数据库；尚未提交的并发接收可能暂不可见，
因此null不代表原请求失败。明确重试仍由现有POST对原key/base/SHA去重，
不增加migration或自动重发。单文件核对复用state/revision/member只读接口。
详见[Context合同](system/CONTEXT_PACKAGE_CONTRACT.md)。

## 来源放弃后的清理回执 — 2026-11-11（未部署）

导入会话读取增加可选`source_cleanup`：固定状态
`pending|failed|blocked|completed`、opaque `revision`及`retryable`。
服务端存储根绑定不返回到analysis_summary。
原DELETE仍先提交取消，再尽力清理；回滚保留文件，清理失败不把已取消事务说成失败。

`GET /api/tasks/active`以独立最多20条窗口返回本人未完成的来源清理，
不挤占活跃任务、也不同时展示该会话旧的分析终态任务。任务结果包含相同回执，
将旧`canceled`拼写归一为`cancelled`。`POST /api/tasks/{import_id}/retry`
重新核对所有权和终态，仅重试已经明确放弃的来源清理，不重新分析/提交导入。
结果未知只读核对。暂停/成功/活动中的来源不符合条件。
单独获确认的账户删除将这些未完成回执移交执行删除的Root，避免级联丢失；
不因此保留被删账户的普通工作区或对其他来源创建删除意图。

Root运行摘要新增可选source_cleanup待处理/受保护会话数；
队列统计补充paused/previewed/analyzing/other并归一取消拼写。
不增加文件名、存储路径、全局删除操作或migration。

## 来源调整与可恢复分析 — 2026-11-10 未发布候选

Session GET 可选 `sources[]` 包含原始来源身份、文件名、扩展名、大小及
服务端递增的 `source_revision`，不暴露存储路径；旧响应仍可读取。
替换 PUT 在 FAILED/PAUSED 时要求 `expected_updated_at`。同一附件的版本
增长可供旧同步路径核对丢失的响应，单纯会话时间变化不能证明替换成功。

新增 `DELETE /api/adaptive-import/sessions/{id}/artifacts/{artifact}`：
JSON `{expected_updated_at}`，明确从本次批次排除整份原始来源。
允许可编辑审阅态及FAILED/PAUSED；拒绝最后一份、派生ZIP文档、过期版本、
其他owner、活动分析及canonical提交状态。启用worker时返回202及新任务，
旧同步路径返回200。剩余来源重新校验，仍需审阅整批并显式提交；不删除
用户本机文件，不允许跳过ZIP中的危险条目后伪装完整导入。
暂存文件在外层事务提交后才清理；失败/回滚保留旧数据。
该排除操作的v1草稿也使用独立文件发布；旧草稿不被未提交操作覆盖，
COMMIT回执丢失时保留可能已发布的文件并返回待核对结果。
未知结果只读核对，不自动重发。详见
[导入合同](system/ADAPTIVE_IMPORT_CONTRACT.md)；没有migration或发布动作。

## 有界 ZIP 后台操作 — 2026-11-09 已发布

精确 `d61b9c6` / CI `42522644855` 已通过完整门禁与独立部署复核，
现役单一 head/current 为 `20261108_0060`。见
[发布回执](execution/BOUNDED_ZIP_IMPORT_RELEASE_2026-11-09.md)；
未自动重试真实用户 ZIP，历史接口检查点不定义当前生产版本。

启用 `IMPORT_BOUNDED_ZIP_ENABLED` 后，全ZIP来源会话的分组、重分析、
分类、排除、保存/选择映射、health和mapping preview返回
**202 + session + operation_task_id**。所有来源替换先流式落盘再入队；
JSON/混合仍用标准内存准入。旧同步200结果保留兼容。

`GET /api/tasks/{id}`的health/preview完成结果为`result.operation_result`。
session/task增加`resource_wait: {reason,next_retry_at,waited_seconds}`；
资源不足时任务保持queued/waiting_resources并按间隔自动重试，不因等待时长
自动失败；源文件与已完成处理保留，用户仍可取消或在需要时继续原任务。
旧版本已暂停的`IMPORT_RESOURCE_WAIT_EXPIRED`任务仍可显式retry并复用原job ID。
资源等待中的canonical提交可cancel，回READY并保留草稿；分析cancel
仍按现有整会话规则。未知POST结果先查原任务，不自动重放。
owner、状态/版本检查和canonical commit授权不减少。已部署migration0060
及内存/兼容边界见[ZIP合同](system/ADAPTIVE_IMPORT_ARCHIVE_CONTRACT.md)。

## 阅读集合与批注收件箱摘要 — 2026-10-31（已发布）

| Method/path | Contract |
| --- | --- |
| `GET /api/reading-list` | 当前账户最多 500 项配置的只读批量投影；`state=unread/read/all`（默认 unread）、`q`（标题，最多 200 字符）、`project_id`、`sort=added_desc/added_asc/last_read`、`limit` 1–100（默认 20）、`offset`。返回 items、筛选后的三状态 counts、total/has_more。不可用对话不返回标题、项目或位置；不读正文、不自动改阅读状态。 |
| `GET /api/annotations/inbox/summary` | owner/subject 私人摘要；q 匹配标题／摘录／评论，按字面处理 `%/_`；项目／对话／五种批注类型／锚点状态过滤，attention 为 orphaned+needs_review；sort=updated/created；limit 默认 50、最大 100。SQL 投影摘录 240、评论 400 个字符及截断标志，不返回全文。 |

两者均 no-store，现有配置 CAS 写入与完整批注接口不变，不新增 migration。
失联批注只打开复核工作区，不把旧坐标声称为有效精确定位。

此接口集合已随 `4b4f34f` 生产版本发布，当前 `be58b12` 继续使用；
运行态和完整 CI 证据以 [当前发布记录](execution/SMALL_ZIP_MEMORY_RELEASE_2026-11-04.md)
及 [项目状态](../PROJECT_STATE.md) 为准。

## 阅读工具 — 2026-11-09 已发布

| Method/path | Additive contract |
| --- | --- |
| `POST /api/imports/{id}/commit` | Optional strict `image_lane_width` 44–8192; first committed value retained on retry. New adaptive-import images fit once within existing conversion/memory limits. No read-side writes or archive reset. |
| `POST /api/conversations/{id}/attachments` | Optional strict `image_lane_width` 44–8192 alongside existing `upload_item_ids`; new authorized/scanned manual images fit once during finalization. Existing committed receipts/settings remain unchanged on retry. Safety skips retain the original with optional `metadata.image_fit_warning`. |
| `POST /api/user-feature-entries/conversation-tag/{source}/merge` | `{target_id, source_revision, target_revision}`; atomic owner-only union (max 2000), saved-search redirect and source-tag removal. CAS/ownership conflict 409, limit 422. |
| `GET /api/conversations?tag_id=...` | Owner tag memberships without a text query; existing status/paging/sort filters apply. Missing/inaccessible tag 404. |
| `POST /api/conversations/{id}/exports/annotations` | `{scope: all/filtered/selected, locale: en/zh-CN, annotation_ids?: UUID[]}`. Scoped IDs required for filtered/selected, forbidden for all; max 2000. Bounded saved-snapshot readable Markdown v2; existing GET and archive v1 remain. |

Optional display metadata `origin: import_fit / upload_fit` does not create a second setting;
explicit image saves remove that origin. Interactive reading-point bookmark
creation deduplicates equivalent locations under the existing subject lock;
offline sync entity IDs and receipts are unchanged. Full boundary and verification:
[Reading tools](system/READING_TOOLS_CONTRACT.md).

## 累计功能补齐 — 2026-10-30（已发布，生产 head 0058）

| Method/path | Contract |
| --- | --- |
| `GET /api/conversations?q=…` | 可选标题子串搜索，最多 200 字符；owner／状态过滤及分页不变，`%`／`_` 按字面处理，不是 SQL 通配符。 |
| `POST /api/conversations/{id}/shares/preview?anchor_message_id=…` | owner-only、no-store；复用分享范围和策略，返回完整轮次、准确范围总数／有界目录及前后轮锚点。不创建 token、Share、事件或访问计数，不是公开链接。 |
| `GET /api/conversations/{id}/new-messages?limit=50` | owner-only、no-store；无显式基线 count 为 null；按未见身份比较，返回计数、首个锚点、至多 100 条摘要。 |
| `POST /api/conversations/{id}/new-messages/baseline` | 显式替换当前账户活跃消息身份集，上限 100,000、超限 413；不改变阅读位置。 |
| `GET/PUT/DELETE /api/user-feature-entries/conversation-tag[/…]` | 沿用配置 CAS 与账户权限；名称 1–40 字符、成员上限 2,000、最多 100 标签；规范化重名／版本／不可用目标冲突为 409。 |
| `POST /api/conversations/{id}/shares` | 新增可选 `content_mode: live / frozen`，默认 live；frozen 的附件、批注／笔记／访客导出、资源上限返回明确 422 错误码，不静默截断。旧 URL 与 live 语义不变。 |
| `GET /api/shared/{token}/*` | frozen 的 bootstrap／reader-turn／message-window／dialogue-index／toc／blocks／locator 从快照读取，仍校验访问策略，范围外消息 404。 |

冻结内容设置不可变；PATCH 的访问／外观仍使用 settings revision。到期回收后
PATCH 为 `FROZEN_SHARE_RECLAIMED`（409），不可复活。见
[数据生命周期](system/DATA_AND_STORAGE.md)。下方 0056 是前次发布检查点。

## 两轮 Web 功能 — 2026-10-30（0056 首批已发布接口）

所有入口沿用同源 owner 认证，不创建新的公开能力；当前生产状态以
`PROJECT_STATE.md` 为准。首批附加表始于 0056，当前单一 head 为 `20261030_0058`。

| Method/path | Contract |
| --- | --- |
| `GET /api/user-feature-entries/{collection}` | 当前 subject 的配置；collection 为 `saved-search / export-preset / reading-list / offline-checklist`，只读值与 revision，不返回 subject。命名类各最多 20、待读最多 500。 |
| `PUT /api/user-feature-entries/{collection}/{entry_id}` | `{expected_revision, value}`，创建为 0，更新必须匹配当前 revision。严格 schema；跨账户／集合 ID 碰撞、重复待读成员、容量／版本冲突为 409；无效字段 422。集合成员在 PostgreSQL 事务锁下串行。 |
| `DELETE /api/user-feature-entries/{collection}/{entry_id}?expected_revision=…` | CAS 删除，204；不可用 404、旧 revision 409。删除配置不删除对话或本机离线副本。 |
| `GET /api/annotations/inbox` | 当前 owner／subject、未删除对话的私人批注，`anchor_status` 可选，`limit` 1–100、`offset`；返回 items／total／has_more 和来源标题。 |
| `GET /api/attachments/directory` | 当前账户的未删除文件目录，支持名称、MIME、使用状态和 `project_id` 筛选，按 `limit` 1–200 和 `offset` 分页。文件名按字面匹配，`%` 和 `_` 不作通配符。项目必须与对话同属一个账户，引用统计只计入该对话的消息。目录不授予额外下载权。 |
| `GET /api/conversations/duplicates` | 当前 owner 精确内容 hash 分组，`status_scope=active/archived/all`、limit 1–100／offset；带文件／批注计数，只读，不证明历史等同。 |
| `GET /api/conversations/{id}/events?lineage_only=true` | 只包含四种 split／merge 事件，created_at／id 降序，沿用 limit 1–200／offset／total；关联事件不替代相关对话的访问检查。 |
| `GET /api/offline/packages/{id}/download` | 既有 owner／文件校验后取得短下载租约，响应 `private, no-store`。ASGI 传输续期／释放，清理跳过有效租约；不改变 ZIP／`.crpkg` 内容合同。 |

配置保存在 PostgreSQL，当前不进入 `.cr`／离线包。前端临时搜索阅读队列仅在
账号隔离 sessionStorage 中保留安全目标和原搜索 URL，最多 100 条／两小时；
不保存摘录，不扩展服务端权限。

## 图片展示比例 — 2026-10-23 source

两个接口均为 owner-only、no-store，不创建公开能力。

| Method/path | Contract |
| --- | --- |
| `GET /api/attachments/{attachment_id}/image-display` | Original/source-bound dimensions and selected percentage; no mutation. Returns `source_sha256`, `scale_percent`, `original_width`, `original_height`, `width`, `height`, `configured` (false before explicit save). |
| `PUT /api/attachments/{attachment_id}/image-display` | JSON `{source_sha256, scale_percent, expected_scale_percent}`; percentages strict whole integers 1–100. Returns the same shape with `configured: true`. 409 stale source/selection or missing safe SVG preview; 413 bounds; 422 invalid/animated input; 429 conversion slot busy; retryable 503 storage conflict. |

**Optional original geometry (2026-11-07 source candidate):** attachment metadata
may include `image_geometry_v1: {source_sha256, original_width, original_height}`.
It is source-bound, orientation-corrected, read-only geometry, not evidence of a
saved percentage. Existing owner, Share and admin single-attachment GET routes
may inspect missing geometry after their existing authorization/scanning checks;
they do not write metadata, generate derivatives or publish URLs. Failed bounded
inspection leaves existing original access available. Full-turn/list serializers
only carry already-stored geometry. New authorized uploads/imports populate it;
raw import metadata cannot assert reserved geometry/display fields. Offline v3
may snapshot it without changing package/Dexie versions. See the
[image contract](system/IMAGE_READING_STABILITY_CONTRACT.md).

The existing public-image URL follows the selected intrinsic size without
changing token; original content/download stay unchanged. See the
[current contract](system/MESSAGE_MARKDOWN_COPY_CONTRACT.md#owner-selected-image-size)
for bounds, same-attachment semantics and external-client limitations.

## 单条消息 Markdown 复制 — 2026-10-22 source

详见[当前合同](system/MESSAGE_MARKDOWN_COPY_CONTRACT.md)。读取计划不公开图片；
只有显式发布 POST 创建稳定能力，其他接口的原有权限不变。

| Method/path | Contract |
| --- | --- |
| `GET /api/messages/{message_id}/markdown-copy` | Owner-only, no-store. Full current `markdown`, `version_id`, referenced attachment `id/mime_type/source_sha256/content_url/available`; no pagination/DOM truncation and no capability creation. |
| `PUT /api/attachments/{attachment_id}/markdown-copy-preview?source_sha256=…` | Owner-only raw PNG body. SVG source binding plus bounded Pillow validation/pixel re-encoding; 204 without publishing. 413/422 invalid bounds, 409 changed source, 429 process busy, 408 body timeout, retryable 503 concurrent storage conflict. |
| `POST /api/messages/{message_id}/markdown-copy` | Owner-only JSON `{base_version_id, attachment_ids}` (max 100). Whole selection validated before capability creation; 409 stale version/missing safe SVG preview. No-store response `{urls: {attachment_id: "/api/public-images/…"}}`. |
| `GET/HEAD /api/public-images/{token}` | Exact 43-character capability only, anonymous raster/PNG read; live deletion/source/scan checks, no-store, HEAD/Range. Missing/unavailable/blocked all 404. No anonymous mutation. |

4 MiB source and preview-upload bounds apply. Portable archive/offline formats
do not serialize capabilities; deleting the conversation file revokes the URL.

## Current released additions — 2026-10-19

The following contracts first shipped in `f3b331a` and remain in current
accepted source `3fbf79d`. Their original exact-source CI and runtime boundaries
are in the [2026-10-19 release record](execution/OOM_RELEASE_2026-10-19.md);
current runtime state is in `PROJECT_STATE.md`, while prior schema/data checks
remain in the [feature release](execution/FEATURE_RELEASE_2026-10-19.md).

Older dated sections below preserve their original checkpoint wording; labels
such as “local only” or “not deployed” describe that checkpoint, not the
current accepted production release.

- `POST /api/adaptive-import/sessions` streams bounded uploaded files into a
  temporary session, creates a durable `adaptive_import_analysis` task and
  returns the session with `analysis_task_id` in queued/ANALYZING state. It
  does not wait for initial format analysis. `GET
  /api/adaptive-import/sessions/{import_id}` exposes current state, phase and
  progress; task-center `/api/tasks/active` and `/api/tasks/{job_id}` expose
  task status/result. `POST /api/tasks/{job_id}/retry` retries a failed initial
  analysis using the same task identity. `POST /api/tasks/{job_id}/cancel`
  requests cancellation; queued work can clean up immediately, while processing
  work waits for worker acknowledgement. The commit route rejects a session
  before the initial analysis is reviewable. This job type reuses existing
  BackgroundJob persistence and needs no migration.
  After COMMIT is attempted, an HTTP error is not proof that the batch was not
  saved. The response asks users to check Tasks before re-uploading, and staged
  sources are retained including when refresh/response preparation fails.
  Pre-commit staging failures retain their definite failure message, roll back,
  and remove only their partial session directory.
- `POST /api/content-cleanup/scans/{scan_id}/protection-preview` creates a
  ten-minute, scan/rule/source/range-bound protected-match confirmation
  preview. Existing decision, range, preview and apply endpoints accept the
  optional signed confirmation token; without it, protected deletion remains
  rejected.
- `GET /api/content-cleanup/scans/{scan_id}/comparison?limit=&offset=`
  returns an owner-scoped, paginated comparison between that rescan and the
  previous scan bound in its server-created rescan admission record.
  It distinguishes added, removed and source-changed candidates using stable
  identities rather than list position or fuzzy text matching.
- `GET /api/conversations/{id}/exports/annotations` downloads a readable
  Markdown projection of all saved, non-deleted annotations for the current
  conversation. It ignores UI filters and selection, uses the prepared-export
  snapshot/file path, and never accepts the Markdown document as a write-back
  format.

Context ZIP manifests use `format_version: "1.1"` and add root
`annotations.md`. `included_content.annotations` remains structured CanJSON
records; `included_content.annotation_document` describes the projection.
`files` contains actual UTF-8 byte size and SHA-256, and the annotation
extension records version, status, path and included count. Current/Index
continuation members are unchanged. See [Context Package](system/CONTEXT_PACKAGE_CONTRACT.md).

Migration `20261017_0052` adds nullable `protection_review`; it is included in
the current single production head `20261022_0053`, with existing rows left NULL. Fixed default Skill ZIPs
remain unchanged; only editable runtimes/reviewed local builds understand the
new annotation projection.

Earlier range-editing source checkpoint (2026-10-15; its then-unapplied 0051
migration is included in current production 0053):

- GET `/api/content-cleanup/scans/{scan_id}/occurrences/{occurrence_id}`
  reads one owner-scoped `CleanupOccurrenceRead`. Occurrence responses add
  nullable `reviewed_ranges` and `edit_token`; unknown/other-owner scans or
  candidates return 404. The token is a state digest, not an access credential.
- PUT on that path plus `/removal-ranges` requires
  `{base_edit_token: string, ranges: [{start_offset: integer, end_offset: integer}] | null}`.
  `ranges` must be present; null restores the full original match. Explicit
  ranges are 1–20 ordered non-overlapping, nonempty absolute Unicode code-point
  intervals inside the original candidate. No text, rule or version replacement
  is accepted. Malformed payloads return 422; stale token/source, invalid bounds,
  ineligible candidate or non-READY scan returns 409. Other-owner scan returns
  404. Success returns `CleanupScanRead` after saving ranges and DELETE.
- A range save never applies cleanup or creates a message version. KEEP/DELETE
  preserves refinement. Preview/apply use the saved exact ranges; preview
  `summary.fragments` counts ranges while selected/applied counts remain
  candidate counts. Refresh preview after any choice/range change.

See [range contract](system/CONTENT_CLEANUP_CONTRACT.md#editable-candidate-ranges-local-source-2026-10-15).
At that checkpoint the change required schema 0051 and had not yet shipped;
the migration is now included in production schema 0053.

Conversation metadata contract (unchanged backend, verified 2026-10-09): PATCH
`/api/conversations/{conversation_id}` returns canonical `ConversationDetail`.
Omitted description preserves it; explicit null/empty/whitespace clears it. The
description schema allows at most 500 Unicode code points, before server trimming;
internal newlines are preserved. A changed description bumps offline_revision;
repeating its current value does not. Rename accepts title/display_title, requires
a nonempty effective title and preserves omitted description/status. Repeating a
title PATCH still bumps revision; the local Web editor avoids untouched initial
writes and compares both title fields before dropping an explicitly reviewed rename.
GET on the same owner-scoped endpoint reads current state, not a save receipt.
The Web helper's optional AbortSignal changes no HTTP payload or backend contract.
See [metadata audit and scoped tests](execution/ux-audit-conversation-metadata-2026-10-09.md).

Project metadata (local-only, 2026-10-09): PATCH `/api/projects/{project_id}`
distinguishes omitted fields from explicit null for `description`, `color` and
`icon`. Omission preserves the stored value; null clears these already-nullable
fields. Null `name`, `sort_order` and `is_archived` retain the legacy no-op
behavior. Ownership, duplicate-name checks and the response shape are unchanged;
no migration is needed. Linked-conversation revision behavior is preserved.
See the [project recovery audit](execution/ux-audit-project-recovery-2026-10-09.md)
for local HTTP verification and the pending browser boundary.

Local offline task recovery (2026-10-08): `BackgroundTaskRead` responses, including
GET `/api/tasks/active` and `/api/tasks/{job_id}`, add nullable `offline_target`.
It contains `scope=conversation|project|all`, `include_assets=none|small|all` and
only the corresponding `conversation_id` or `project_id` (other IDs are null).
Missing legacy attachment mode defaults to all; invalid/missing scope data or
unrelated task types return null. The field never exposes the full job payload,
known revisions or storage paths. Existing task owner checks and fresh offline
admission authorization still apply. Generic task retry remains a server-only
compatibility API; new Web recovery enters the existing device download pipeline.
No migration. See [offline task recovery](system/PWA_OFFLINE_RESILIENCE_CONTRACT.md#task-center-recovery--2026-10-08-worktree-not-deployed).

Local cleanup source safety (2026-10-08): preview/apply now bind exact source
bytes, including `replace_current` and whitespace-only edits with unchanged
canonical hashes. Preview returns 409 if source changes during preparation;
existing candidate `stale` and conflict fields expose outdated scan sources.
Concurrent version writes return 409 rather than overwriting a changed base.
No new public request fields; internal source fingerprints use migration 0050.
See [source identity](system/CONTENT_CLEANUP_CONTRACT.md#source-identity-and-concurrent-editing-local-2026-10-08).

Local scan lifecycle (2026-10-08): POST `/api/tasks/{id}/cancel` now accepts
owner-scoped `content_noise_scan` jobs. QUEUED stops immediately; processing
acknowledges cancelling until the current chunk ends. Scan reads add optional
`background_job_status` and project FAILED/CANCELLED from the bound job. Latest
import scan reads retain cancelled results beyond general terminal visibility.
No migration; see [scan execution](system/CONTENT_CLEANUP_CONTRACT.md#scan-execution-and-cancellation-local-2026-10-08).

Local dismissal recovery (2026-10-08): DELETE `/api/content-cleanup/scans/{id}`
is idempotent for retained owner-scoped dismissal receipts. It atomically ends
the review and scan task without changing message versions. New GET
`/api/content-cleanup/scans/{id}/dismissal` returns DISMISSED/server time,
REVIEW/live scan, or 404; it never repeats the write. Missing/foreign DELETE
remains 409, and cleanup `/outcome` never reports dismissal as applied content.
No migration. See [dismissal contract](system/CONTENT_CLEANUP_CONTRACT.md#empty-results-and-dismissal-local-2026-10-08).

Local rescan recovery (2026-10-07): POST `/api/content-cleanup/scans/{id}/rescan`
accepts optional UUID `Idempotency-Key`. GET
`/api/content-cleanup/scans/{id}/rescan-requests/{request_id}` performs an
owner-scoped read-only check; found replies contain job/status and nullable scan.
Ended retained requests return 409 on replay. Scan reads add `previous_scan_id`.
Migration `20261007_0049` indexes the durable admission key independently from
cleanup-completion lookup. Global requests also survive actual cleanup apply.
Legacy calls remain supported. See [rescan recovery](system/CONTENT_CLEANUP_CONTRACT.md#rescan-recovery-local-2026-10-07).

Local system noise publication (2026-10-07): Root-only list and new
GET `/api/admin/noise-rules/{id}` return `publication_token` and
`published_revision` (null when withdrawn). PUT `/{id}/publication` accepts an
optional `base_publication_token` and adds `rule` to the existing response.
DELETE accepts the same optional JSON base; `?return_state=true` returns the rule
with 200, while legacy DELETE still returns 204. Stale bases return 409, including
name-only changes and withdrawal/republish cycles. New Web always supplies the base.
Checks are read-only; acknowledgements and audits correspond to the locked write.
See [publication recovery](system/CONTENT_CLEANUP_CONTRACT.md#administrator-publication-recovery).

Local personal rule editing (2026-10-07): rule reads return optional `edit_token`;
PATCH, trial and learn accept `base_edit_token` (64 lowercase hexadecimal digits).
Trial returns its effective base and signs it together with the existing edit
fields. Stale supplied bases return 409; legacy trial/learn without the field
remain usable only when the signed observed state still matches. Name-only edits
reuse matcher revisions and preserve enablement. Direct legacy PATCH without a
base remains supported. No migration; pre-update in-flight edit trials require
another trial. See [explicit learning](system/CONTENT_CLEANUP_CONTRACT.md#exceptions-and-explicit-learning).

Local noise selection scope (2026-10-07): GET
`/api/content-cleanup/scans/{id}/review` adds
`selection_summary: {selected, selected_elsewhere, protected}`. Counts cover all
pages of the current filter and other selected groups in the same owned scan.
This is read-only, backward-compatible metadata; no selection/apply contract or
migration change. See [selection scope](system/CONTENT_CLEANUP_CONTRACT.md#selection-scope).

Local personal noise-rule recovery (2026-10-07): existing PATCH/DELETE
`/api/content-cleanup/rules/{id}` responses remain unchanged. The Web client adds
cancellation/deadline handling and uses GET `/api/content-cleanup/rules` for a
read-only current-state check after an unconfirmed action. It does not toggle,
select or delete while checking. See the
[personal rule contract](system/CONTENT_CLEANUP_CONTRACT.md#personal-rule-actions-local-2026-10-07).

Local global-noise admission (2026-10-07): POST
`/api/content-cleanup/rules/scan-existing` accepts optional UUID
`Idempotency-Key`. Same-account retries return the original scan; a request whose
review is gone returns 409 without admitting another task. New explicit keys
recheck current data/rules/exceptions; no-header callers keep legacy reuse.
GET `/api/content-cleanup/rules/scan-existing/requests/{request_id}` returns
`{found:false}` or owner-scoped `{found:true, job_id, status, scan}` (nullable scan).
It is read-only and recovers closed-review task records. See
[global scan recovery](system/CONTENT_CLEANUP_CONTRACT.md#global-scan-admission-recovery).

Local exception recovery (2026-10-07): GET
`/api/content-cleanup/scans/{id}/occurrences/{occurrence}/exception` adds
`exception_saved`, current `decision`, and `scan: CleanupScanRead`. It reports
owner-scoped current state without writing an exception or decision. POST keeps
`id` and adds `scan`, serialized within the save transaction before commit.
Web reads/writes accept cancellation and a 20-second deadline; unknown responses
can be checked without another POST. Existing DELETE remains owner-scoped and
idempotent. See [exception recovery](system/CONTENT_CLEANUP_CONTRACT.md#exception-recovery-local-2026-10-07).

Local rule learning recovery (2026-10-07): the Web uses existing GET
`/api/content-cleanup/rules` to check an unconfirmed personal save against the
current selected configuration. It does not repeat the learning POST during a
check. Trial, learning, list and revision helpers accept cancellation and a
20-second client deadline; no HTTP response shape or permission change.
See [rule editor recovery](system/CONTENT_CLEANUP_CONTRACT.md#rule-editor-recovery-local-2026-10-07).

Local cleanup differences (2026-10-07): GET `/api/content-cleanup/scans/{id}/preview`
adds `items[].removed_ranges` (`start_offset`, `end_offset`, Unicode code points).
These describe validated selected occurrences in source order; conflicted messages
return `[]` and retain identical before/after source. No change to `preview_token`,
full text, counts, paging or apply authorization. See
[cleanup presentation](system/CONTENT_CLEANUP_CONTRACT.md#candidate-and-result-presentation).

Local noise navigation (2026-10-07): GET `/api/content-cleanup/scans/{id}/groups`
adds optional `q` (up to 200 characters), literal case-insensitive title search
before pagination. GET `/api/content-cleanup/scans/pending?import_id=<UUID>`
returns at most the latest associated job's pending scan after import/scan/job
ownership checks; foreign or missing imports return 404. Import rescans retain
the existing `parent_task_id`; no migration or new scan is created by either GET.
See [cleanup navigation](system/CONTENT_CLEANUP_CONTRACT.md#import-entry-and-review-navigation).

Local cleanup completion (2026-10-07): owner-scoped GET
`/api/content-cleanup/scans/{id}/outcome` returns `status` (COMPLETED / REVIEW /
APPLYING), cumulative `applied`, `conflicts`, `remaining`, and `completed_at`.
Unknown/dismissed/foreign scans return 404. A repeated completed POST `/apply`
replays its original per-attempt `{applied, conflicts}` without writing a version;
the previous GET scan 404 behavior is retained. Task `result.cleanup_apply` exposes
the safe completion summary, never its internal replay response. See
[the cleanup contract](system/CONTENT_CLEANUP_CONTRACT.md#completion-recovery-local-2026-10-07).

Local noise-review recovery (2026-10-07): PATCH
`/api/content-cleanup/scans/{id}/decisions/filter` retains its existing result
fields and adds `scan: CleanupScanRead`, with counts computed in the decision
transaction and returned only after commit. PATCH `/decisions` keeps its existing
scan response and now computes it before commit as well. Ownership, decisions,
preview tokens and apply semantics are unchanged; no migration. See the
[review recovery contract](system/CONTENT_CLEANUP_CONTRACT.md#review-recovery-local-2026-10-07).

Task read responses add nullable `source_label` and `export_format`, keeping
`label` compatible. Source metadata comes from the owner-scoped job payload;
batch admission snapshots up to two owned titles in selection order. Recognized
formats are `cr_v2`, `context_package`, `markdown_bundle`, `canjson_bundle`,
`canjson_batch`, `attachments_zip`; unknown values are omitted. List/read/retry
and cancel return the same presentation contract, never raw payload storage keys.
No migration or change to task/export retention is required.

Dedicated Context worker failures use stable `CONTEXT_EXPORT_*` codes:
`INTEGRITY`, `LIMIT`, `STORAGE_UNAVAILABLE`, `SOURCE_CHANGED`,
`SOURCE_UNAVAILABLE`, `ACCOUNT_UNAVAILABLE`, `ASSET_UNAVAILABLE`.
They leave no downloadable partial result; missing objects instead produce an
explicitly partial Raw package. Reading-scope limits count selected messages only.
See [Context Package Contract](system/CONTEXT_PACKAGE_CONTRACT.md) for bounded
streaming, snapshot/live publication fences and unchanged Current/Index semantics.

Direct `/api/conversations/{id}/exports/markdown`, `/exports/canjson`, legacy
`/export` and synchronous POST `/exports` now prepare one PostgreSQL snapshot
before response delivery. Filenames, MIME types and formats remain compatible;
Content-Length is supplied. Temporary storage failure returns sanitized 503;
permission and missing-resource behavior is unchanged. See the
[direct-download contract](system/ARTIFACT_LIFECYCLE_CONTRACT.md) and
[release status](execution/DIRECT_EXPORT_SNAPSHOT_2026-10-06.md).

Released in 50f6de4, 2026-10-19: legacy Markdown uses incremental
generation before the same spool, preserving its MIME/name/content semantics.
Legacy conversation `.cr` reads now enforce `CANJSON_MAX_LINE_BYTES` on JSON
documents/JSONL records and the existing `BUNDLE_MAX_COMPRESSED_BYTES`,
`BUNDLE_MAX_EXPANDED_BYTES`, `BUNDLE_MAX_OBJECT_BYTES` limits before parsing or
asset staging. Ordinary v1/v2/v3 archives remain readable within those limits;
oversized archives/records fail explicitly rather than being fully allocated.
This does not change personal/system `.cr` format versions or Context members.
See [local OOM follow-up](execution/OOM_IMPORT_EXPORT_FOLLOWUP_2026-10-19.md).

## Export lifecycle extension (deployed 2026-10-06)

Migration `20261006_0048` adds owner-scoped `/api/exports/{id}` GET status,
POST `/usage`, `/release`, `/download-claims` (JSON `session_id` UUID), and POST
`/regenerate` (Idempotency-Key). The original GET `/download` accepts an optional
single-use `claim`; legacy requests still work. Status exposes original expiry,
availability, cleanup failure code and a regeneration action without storage paths.
Root `/api/admin/features` accepts `export_retention_minutes` (1–60, default 3)
and `export_release_on_close` (default true), preserving omitted fields.
See [artifact contract](system/ARTIFACT_LIFECYCLE_CONTRACT.md) and
[release evidence](execution/DEPLOYMENT_EXPORT_RETENTION_2026-10-06.md); export, maintenance, archive and Task Center clients are integrated. Legacy artifacts can return a null retention_seconds while preserving expires_at.

## Support requests (deployed 2026-10-06)

The [support contract](system/SUPPORT_REQUEST_CONTRACT.md) owns lifecycle, limits,
notification and archive semantics. User/admin UI and contextual import/merge
entries are deployed in `5d48b68`; see the production acceptance and SMTP limits in
[deployment evidence](execution/DEPLOYMENT_SUPPORT_2026-10-06.md).

| Path | Methods / purpose |
|---|---|
| `/api/me/requests` | GET filtered page; POST create (Idempotency-Key) |
| `/api/me/requests/{id}` | GET detail with message offset/limit |
| `/api/me/requests/{id}/messages` | POST reply with base_revision/key |
| `/api/me/requests/{id}/decision` | POST WITHDRAW only |
| `/api/admin/requests` | GET Root-only filtered page, audited |
| `/api/admin/requests/{id}` | GET Root-only detail, audited |
| `/api/admin/requests/{id}/messages` | POST Root reply |
| `/api/admin/requests/{id}/decision` | POST APPROVE/REJECT/RESOLVE/REQUEST_INFO |
| `{inbox}/{id}/messages/{message_id}/retry-mail` | POST own failed/unavailable notification retry with key |
| `/api/admin/users/{id}/limit-overrides` | GET effective/granted bounds; PUT revisioned explicit reset/change |

`/api/auth/capabilities` adds actual user limits, `limit_hard_bounds`, separate
`maximum_import_total_mb` and configured `support_mail_available`. New batch size
failures return `IMPORT_TOTAL_SIZE_LIMIT`; all values still obey global feature gates.
`POST /api/conversations/merge` returns 422 with `detail.code=MERGE_MESSAGE_LIMIT`
and the existing human-readable `detail.message` when the effective count is
exceeded. Rejected admission creates no merge job.

2026-10-06 已部署的 Skill 首选统一：
`GET /api/skills` 返回每用途一个有效系统项与本人全部语言来源的文件；`locale` 只作为
尚未解决的旧首选分歧读取提示。`POST /api/skills` 和 `/resolve` 的 locale 可省略；
`PUT /api/skills/selections` 的 locale 可省略或为 null，显式选择原子写入两个兼容槽。
响应增加 `legacy_selection_conflict`、`is_legacy_preferred`，保留旧个人选择供明确统一。
`GET /api/admin/system-skills?effective=true` 合并等价旧默认项，非等价默认项返回
`legacy_default_conflict`；不带参数的历史清单保留。管理员默认/替换/恢复按用途生效，
个人选择不变。禁止禁用或删除同用途最后一个可用系统文件。完整 Bundle 摘要用于去重，
不能只比较主指令。无 migration 增量。

2026-10-05 已部署 `GET /api/conversations/{id}/continuation/guidance`：本人范围的
只读引导统计，返回 Index 声明范围外的消息/字符数、阈值、来源 revision 和是否建议维护。
范围不能对应时返回 unknown/null，不阻断文件保存。它不是语义校验接口；见
[Context 合同](system/CONTEXT_PACKAGE_CONTRACT.md)。

2026-10-03 离线 v3 增加可选消息 `annotation_versions`（仅本人批注需要的历史版本）、
对话 `project_context` 和附件来源字段，沿用现有下载接口与 Dexie v2。项目说明更新会
递增关联对话离线 revision。旧包缺失这些字段仍可读取；离线导出明确记录缺失锚点，
保留引用文字，不猜测替换版本。详见 [离线合同](system/PWA_OFFLINE_RESILIENCE_CONTRACT.md)。

2026-10-03 Context 写出：专用导出现在统一使用 canonical JSONL v2，与实际默认
Acquisition/Maintainer 的读取器兼容。正文使用 `content_markdown`，附件引用为独立
`attachment_ref`；保留批注锚点版本与白名单来源显示信息。部分范围排除无关附件及
Current/Index。应用回传依然直接更新文件，不恢复候选、语义校验或采用流程。
详见 [Context 合同](system/CONTEXT_PACKAGE_CONTRACT.md)。

Candidate API retirement (2026-10-03): all legacy candidate routes now return
410 CONTEXT_CANDIDATE_FLOW_RETIRED after conversation ownership checks; foreign
accounts receive 404. They are absent from OpenAPI. Only direct files, whole-package
return, state and saved revisions remain supported. Queued legacy context_validation
jobs fail with CONTEXT_VALIDATION_RETIRED without new validation receipts; retry is
blocked and the task UI points to direct updates. Historical rows/private fixture
services remain for compatibility, not a reachable user workflow. No data was erased.

Latest input update (2026-10-03): Skill upload/replacement accepts ZIP and Markdown.
Markdown is automatically stored as a compatibility Bundle, preserving original
instructions and the Skill display name; downloads use that name with `.zip`.
System defaults remain the three supplied ZIPs. No Skill viewer is added.
This supersedes earlier ZIP-only input statements below.

## Skill ZIP write contract (2026-10-03)

Personal Skill creation/replacement and administrator Bundle creation/replacement
accept `.zip` or `.md`; Markdown becomes a same-name compatibility ZIP. Legacy administrator JSON content
creation and content PATCH return 422. Metadata operations and legacy content
reads remain compatible. Replacement retains base-revision conflict protection.
The settings UI offers ZIP download/replacement without content/history viewing.

## Skill Bundle backend（2026-10-02 implementation checkpoint）

- `POST /api/skills` accepts `.zip` Bundles or legacy `.md`; response adds
  `bundle_revision` and revision-pinned `bundle_url`. Existing text routes remain.
- `POST /api/skills/{id}/revisions`: multipart `file`, `base_revision`; owner only.
  Stale base returns 409; identical current content retry is idempotent.
- `GET /api/skills/{id}/revisions`: owner-only history, offset/limit (50 default,
  100 maximum). `GET /bundle?revision=N` downloads the complete selected Bundle.
- `GET /api/skills/{id}/revisions/{N}/members` lists bounded member metadata;
  `GET /member?path=...` returns a non-executable file response.
- Root: `POST /api/admin/system-skills/bundle`,
  `POST /api/admin/system-skills/{id}/revisions`, history GET and
  `GET /api/admin/system-skills/{id}/revisions/{N}/bundle`.
- Root member inspection: `GET /api/admin/system-skills/{id}/revisions/{N}/members`
  and `/member?path=...`. Historical system members are not public.
- Categories include `CONTEXT_MAINTENANCE`. Disabling/deleting the last active
  system Skill is refused; legacy text content PATCH returns 422. File replacement
  uses the revisions endpoint with `base_revision`.
- `GET /api/skills/system/{id}/bundle?revision=N` serves the active system revision
  only. Personal files, withdrawn revisions and storage keys are not exposed.
- Skill DELETE retains its 204 response. Unreferenced member files are reclaimed
  through owner-scoped `skill_object_cleanup` tasks; existing task GET/retry apply.
  Task results expose removed/retained counts, never private storage keys.
- Limits: ZIP upload 16 MiB, 256 members, 32 MiB expanded total, 8 MiB per member,
  512 KiB SKILL.md. Unsafe paths, links, encrypted/duplicate entries are rejected.


## 邀请、审计与删除后清理（工作树，2026-10-02）

- `GET /api/admin/access/invitations/page`：Root，`state=ALL|PENDING|USED|EXPIRED|REVOKED`、
  `offset>=0`、`limit=1..100`（默认20），返回 items/total/offset/limit；无令牌、摘要或链接。
  旧 invitations 数组保留；撤销幂等，与一次性注册使用串行化。
- `GET /api/admin/audit/page`：Root，`action/actor/target/result`、可选
  `actor_user_id/target_user_id`、带时区 `created_after/created_before`、offset/limit；
  默认20、最大100。账户文字按字面匹配，历史已删除账户完整UUID仍可检索。
- `GET /api/admin/audit/actions`：最多200个现有操作代码。旧 `/audit` 数组保留。
- 用户删除任务结果增加 `account_deleted/asset_cleanup_status/asset_cleanup_pending`；
  canonical 已提交但文件清理未完成时，`POST /api/tasks/{id}/retry` 仅重试剩余清理。
  存储键不进入API结果，不重复删除账户或写完成审计。
  `/api/tasks/active` 另保留最多20项待清理删除结果，超过普通终态窗口仍可重试；
  已完成清理的记录继续遵循原有终态保留时间。

详见 [Administration Contract](system/ADMINISTRATION_CONTRACT.md)。

## 系统归档任务（工作树，2026-10-02）

归档预检、账户映射与恢复均为 Root 专用，普通用户返回 404。系统 `.cr` 恢复只走异步审查流程；旧同步 `/api/system/archive/restore` 已移除。恢复为新增式，不要求目标实例为空，也不覆盖目标全局策略。

| 方法 | 路径 | 行为 |
| --- | --- | --- |
| GET | `/api/system/archive/capabilities` | 上传限制、上传保留时长、追加式恢复能力与 SMTP 状态 |
| GET | `/api/system/archive/tasks` | 本人系统任务，`before` 游标、`limit` 1–100 默认30；实时 artifact 状态 |
| POST | `/api/system/archive/previews` | multipart `file` + 必填 `Idempotency-Key`，202 后台预检 |
| GET | `/api/system/archive/previews/{id}/accounts` | `offset/limit/unresolved_only`，总数/未决数/全清单 revision |
| GET | `/api/system/archive/account-targets` | `q/offset/limit` 搜索目标账户 |
| PATCH | `/api/system/archive/previews/{id}/accounts/{source_key}` | `base_revision/decision/target_user_id`；NEW/EXISTING 草稿，冲突409 |
| POST | `/api/system/archive/restores` | `preview_job_id/content_digest/ownership_revision`，202；显式账户映射、配置选择与重复恢复幂等 |
| DELETE | `/api/system/archive/previews/{id}` | 204移除临时来源；活跃任务409 |

导出沿用 `/api/system/archive/exports`；同 key 并发去重、不同选项409。上传24小时
后不能新确认，已确认恢复仍可完成。详见 [Data Archive Contract](system/DATA_ARCHIVE_CONTRACT.md)。
映射到既有账户时，归档偏好不会静默替换当前值；对应账户会收到可执行的站内选择。
新建账户保留归档偏好，但必须按恢复结果重新设置密码。

## 归档偏好采纳

`GET /api/preferences` 与偏好同步回执会附带当前账户尚未处理的
`archive_preference_adoptions`。既有账户完成系统归档映射后，可逐项明确采纳或保留当前值：

| 方法 | 路径 | 行为 |
| --- | --- | --- |
| POST | `/api/preferences/archive-adoptions/{id}` | `{decision: "adopt" \| "keep"}`；仅能处理本人待决定项；同一决定可幂等重试，反向重复决定返回 409 |

## 个人数据归档（工作树，2026-10-02）

下列接口严格限定当前有效账户；Root 在此也只能访问本人归档。写入执行
既有同源检查，任务重入复用 `/api/tasks`，不会向管理员系统备份接口回退。

| Method | Path | Contract |
| --- | --- | --- |
| GET | `/api/me/archive/capabilities` | 当前 `maximum_upload_bytes` 与 `upload_lifetime_hours` |
| GET | `/api/me/archive/tasks` | 本人归档任务；`limit` 1–100（默认 30），可选 `before` 任务 UUID 游标；结果补当前 `expires_at`、`artifact_available` |
| POST | `/api/me/archive/exports` | `{include_archived: true}`；必填 `Idempotency-Key`（1–160 字符），202 `BackgroundTaskRead` |
| POST | `/api/me/archive/previews` | multipart `file`、必填 `Idempotency-Key`；按大小上限分块落盘后返回 202 预检任务，ZIP 解析在 worker |
| POST | `/api/me/archive/restores` | `{preview_job_id, content_digest, include_preferences: false}`；成功预检后显式确认，202；同预检重复确认复用任务 |
| DELETE | `/api/me/archive/previews/{preview_id}` | 204，移除临时上传，不删除已恢复内容；有关联活跃任务时 409 |

个人任务类型：`personal_archive_export`、`personal_archive_preflight`、
`personal_archive_restore`。支持既有任务取消/失败重试。导出下载仍为
`/api/exports/{artifact_id}/download`，仅已提交的本人导出可访问，按生成时记录的临时保留策略到期
后 410；上传来源永不通过该接口提供下载。预检结果包含 counts、最多各
50 个项目/对话标题、缺失附件数量与规范化摘要。偏好默认不导入；归档正文
和所有内部引用经重映射后新增恢复，按账户与内容摘要持久幂等。

主要错误：401 未登录，403 账户不可用，404 无权访问/不存在，409 状态或
确认选项冲突，410 上传过期/已移除，413 超出上传上限。后台未知异常只提供
静态安全信息，不回传 SQL 参数、正文或存储路径。详细合同见
[Data Archive Contract](system/DATA_ARCHIVE_CONTRACT.md)。

## 修改邮箱（工作树，2026-10-01）

以下接口需要有效的同账户 USER 会话；ADMIN 邮箱仍由部署配置管理。
所有写入执行同源检查，返回 no-store。无需新增 migration。

| Method | Path | Contract |
| --- | --- | --- |
| GET | `/api/auth/email-change` | 返回 `pending: {target_email, expires_at} \| null` 和 `email_delivery_available`，仅当前账户 |
| POST | `/api/auth/email-change/request` | `{new_email, current_password}`；校验当前密码后发送 30 分钟一次性邮件，返回 `{target_email, expires_at}`；重发使用同接口并替换旧授权 |
| POST | `/api/auth/email-change/cancel` | 撤销当前账户未完成的邮箱修改，204；不更改邮箱 |
| POST | `/api/auth/email-change/preview` | `{token}`；验证用途、账户、版本和有效期，仅返回目标/到期时间，不消费授权 |
| POST | `/api/auth/email-change/confirm` | `{token}`；原子更换邮箱、撤销其他会话和旧重置/验证授权，返回更新后的 `AuthSessionRead`，保留当前 session token 和 UUID |

发起前检查 SMTP 和邮箱唯一性，确认时再次检查唯一性并由 PostgreSQL 约束兜底。
错误为 401（未认证）、403（不允许的账户）、409（邮箱不可用）、422（输入/授权无效）、429（限流）、503（邮件暂不可用）。邮箱验证链接使用 fragment，GET 不消费。完整身份与恢复合同见 `system/AUTHENTICATION_CONTRACT.md`。

## Offline conflict resolution (working tree, 2026-10-01)

`POST /api/annotations/sync` accepts additive `action: "resolve"` for an
annotation or notebook. `entity_id` is the canonical ID and `base_revision` is
the compared canonical revision. The payload contains `conflict_copy_id`,
`conflict_revision`, `choice` (`local`, `server`, `merge`), and the selected
`annotation` or `notebook` content; an annotation deletion uses `deleted: true`.
Server choice needs no replacement content. Schema validation rejects incomplete
requests; subject/conversation ownership and both revisions are checked before
writing. Changed revisions return 409 with the copy intact. Canonical content,
copy removal, annotation search, notebook-reference remapping and receipt commit
atomically. Exact operation replay returns the saved receipt with `duplicate`,
without requiring the removed conflict copy to exist. Existing upsert/delete
calls and response shapes are unchanged. No migration is required.

## Offline download admission (working tree, 2026-10-01)

`POST /api/offline/packages` keeps its existing payload and now enforces stable
replay for `Idempotency-Key` (at most 200 characters): the same account/key and
request returns the same job, including terminal jobs; a changed scope, IDs,
known revisions or asset tier returns 409. PostgreSQL serializes concurrent
admission. Clients persist the key/request before sending, and deliberately use
a new key to rebuild a cancelled or failed generation. Existing task status and
cancel endpoints remain authoritative; no second server queue is introduced.
Package v3 adds optional attachment `downloadable` metadata while preserving
v1/v2 readers and the current format number. Details are in
`system/PWA_OFFLINE_RESILIENCE_CONTRACT.md`.

## 当前账户接口合同（工作树，2026-09-01）

私有 API 需要 owner session，并按已认证用户 UUID 限定返回记录。首次部署账号是
唯一 `ADMIN`，普通注册账号为 `USER`；`/api/admin/*` 仅管理员可用。Share 和
Offline 保持原有 token/local 边界。该合同已在工作树实现，等待
`20260901_0030_multi_account_users.py` 的生产 migration 与发布。

## Adaptive Import (2026-08-22)

JSON / Markdown sources use a session-oriented API. Analysis creates
InputGroups and StructureFamilies, resolves Built-in or Learned Profile
revisions, and produces canonical drafts for the existing durable commit path.
Unknown and drifted Families use one unified Mapping endpoint; validation is
performed on every group in the Family. `.cr` remains an independent archive
preview/restore path. See [Adaptive Import Contract](system/ADAPTIVE_IMPORT_CONTRACT.md).

`POST /api/adaptive-import/sessions` accepts an optional multipart
`target_project_id`; it is checked for ownership and archive status before the
session is queued. Plain Markdown with no reliable repeated message boundary
uses the safe built-in single-message mapping and imports the complete file as
one `assistant` message. It does not override empty, invalid-encoding,
instruction-package or malformed-fence rejection.

`PUT /api/adaptive-import/sessions/{id}/destination` changes the destination
of an adaptive session before canonical commit. The body is
`{ "target_project_id": "<uuid>" | null }`; `null` means unclassified.
The response is the normal session payload, and the server locks the change
once import processing/commit has started. Existing JSON/Markdown pairing,
alignment and `.cr` preview/restore semantics remain unchanged.

## Attachment Renderer supporting APIs (2026-08-09)

| Method | Path | Contract |
| --- | --- | --- |
| `GET` | `/api/attachments/{id}/text/search?q=&limit=&cursor=` | Bounded literal text search with signed continuation cursor; stale object/query cursors return `cursor_stale` |
| `POST` | `/api/attachments/{id}/derivatives/{type}` | Queue `text_extract`, `image_thumbnail`, or `image_preview` through the existing worker |
| `GET/HEAD` | `/api/attachments/{id}/derivatives/{type}/content` | Authorized derivative content using the shared single-byte-Range contract |
| `POST` | `/api/conversations/{id}/attachment-downloads` | Owner-only bounded background ZIP of active available conversation Attachments |
| `GET` | `/api/capabilities` | Abstract Viewer/Range/derivative/search/batch flags only; no database schema details |

Owner, Share and derivative content authorization occurs before file stat/read. Share cannot enumerate owner attachments or create derivative/batch jobs. Offline never calls search or job endpoints. See [Attachment Renderer Contract](system/ATTACHMENT_RENDERER_CONTRACT.md).

## Current task additions (2026-08-04)

2026-10-06 deployed addition:
`POST /api/conversations/batch-export` accepts `conversation_ids` (1–5000 distinct
UUIDs, ordered) and required `Idempotency-Key` (1–200 characters), returning
`202 BackgroundTaskRead`. Same owner/key/order reuses the job; another order
conflicts with 409. Missing or foreign sources return 404 without partial queueing.
`conversation_batch_export` supports existing task cancellation/retry and export
download/retention/regeneration. Result includes `artifact_id`, `filename`,
`byte_size`, `conversation_count`, `expires_at` and the normal lifecycle fields.
The download is `application/zip`, with numbered `.canonical.jsonl` entries.
Stable failure codes are `BATCH_EXPORT_SOURCE_UNAVAILABLE`,
`BATCH_EXPORT_ACCOUNT_UNAVAILABLE`, `BATCH_EXPORT_LIMIT` and
`BATCH_EXPORT_STORAGE_UNAVAILABLE`. See the Artifact Lifecycle Contract.

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/tasks/{job_id}/cancel` | Cancel a conversation merge or ordered deletion. A running job returns `cancelling`; a queued/already-cancelled job returns `cancelled`; completed or unsupported tasks return `409`. Unexpected request/commit failures roll back and return a generic `500` with a correlated request ID, not exception text. |
| `POST` | `/api/conversations/batch-delete` | Queue ordered permanent deletion of one or more conversations; returns `202 BackgroundTaskRead`. The task commits one conversation at a time, reports `deleted_ids` progress, and supports stopping only the not-yet-started items via `/api/tasks/{job_id}/cancel`. |
| `GET` | `/api/conversations/batch-delete/requests/{request_key}` | Read the authenticated owner's retained deletion admission; returns `{found, task}` without submitting or restarting deletion. Included in accepted source `f3b331a`. |

Ordered deletion 的兼容更新保留可选
`Idempotency-Key`；非空 key 最长 200 字符。相同账户/key 绑定按首次出现去重后的
conversation ID **顺序**，所有保留状态均返回同一个最早任务，包括 failed/cancelled，
不会自动重新 admission。改变目标或顺序返回 `409 DELETE_REQUEST_CONFLICT`。
回执 replay 先于当前源对话存在性校验，原任务删掉源之后仍可返回原回执。
PostgreSQL 沿用账户/key 事务 advisory lock；没有新增 migration 或 worker 并发。

回执 GET 的 key 长度为 1–200 字符，存在时 `found=true` 并返回正常
`BackgroundTaskRead`，不存在时 `{found:false, task:null}`。不返回原 payload/key，
不校验源仍存在，不受 Task Center active-result 窗口限制；仅在原任务记录保留时
可恢复。读取失败不是不存在。前端不自动 GET 或 POST；只在用户主动核对得到
明确 missing 后，允许再次危险确认并以原 key/目标重试。详见
[删除请求审查](execution/ux-audit-conversation-delete-admission-2026-10-14.md)。

`GET /api/tasks/{job_id}` and `GET /api/tasks/active` expose `cancellable` and `attempt_count`. Task status includes `cancelling` and `cancelled`. Merge results preserve canonical versions, render blocks, source refs and annotation mappings and commit atomically. Deletion task results contain `deleted_ids` and per-item `failed` entries when applicable. New per-item deletion failures use the stable `CONVERSATION_DELETE_FAILED` error code rather than raw exception text; the failed conversation remains available and later items can still finish.

New unexpected generic `BackgroundJob` failures persist `TASK_FAILED`, not raw
library, database or filesystem exception text. Explicit user-facing domain
errors keep their bounded existing recovery messages/codes (including offline,
Context/export and import-admission signals); legacy plain `ValueError` branches
retain only a fixed set of authored conditions. Worker logs retain exception
class, not exception text. This does not rewrite historical task rows or change
the separate canonical `ImportRecord` worker's stable failure policy.
Canonical-import failures keep authored draft/memory diagnostics where safe;
wrapped commit or unexpected exceptions are stored as
`IMPORT_COMMIT_FAILED` or `IMPORT_FAILED`, not raw persistence details.

Adaptive analysis sessions and analysis/canonical-import task reads may add
optional `failure: {code, stage, retryable}`. Known memory/queue/budget causes
survive exception wrappers; unknown details remain private. Existing tasks with
known legacy memory messages remain readable. Explicit analysis retry keeps the
same job and retained source, without reupload or automatic infinite retry.
The bounded single-document ZIP policy is specified in the
[ZIP contract](system/ADAPTIVE_IMPORT_ARCHIVE_CONTRACT.md#bounded-small-zip-memory-policy).
No migration is required.

Public task projections also guard records written by older workers: only a
finite set of established recovery codes/messages and bounded numeric draft/
retry diagnostics are returned. Unknown error text becomes `TASK_FAILED`
(`IMPORT_FAILED` for import status/session reads, or the existing safe archive
failure message). This applies to task list/detail and receipt projections,
import status/adaptive sessions, bound noise-scan job errors, and batch-deletion
item errors. Recognized offline integrity, export limits, memory admission,
archive recovery, fixed attachment/scanner/download recovery messages and draft
diagnostics remain actionable; dynamic provider values or private suffixes do not. This is read-time
classification only; no stored history is rewritten and no migration is needed.

Committed import result IDs retain the primary conversation first, followed by
deduplicated event-time/ID ordering. If the primary is deleted and its FK becomes
null, remaining batch conversations are still resolved from their import events;
after all results are deleted the task remains committed with no result links.
Committed task and import-status reads omit results with either deletion marker
(`status=deleted` or nonnull `deleted_at`) or ownership no longer matching the
import; unowned legacy imports match only unowned results. Archived results
remain readable. A primary with no import event is checked separately rather
than trusting its FK. Conversation/message counts use the surviving result IDs;
stored import status, primary and event history are not rewritten.
Reads resolve only that import's matching ID rows rather than loading global
import-event payloads; later concurrent deletion can still invalidate a link.

所有业务接口以 `/api` 为前缀。浏览器应使用相对 URL，不应直接拼接 FastAPI 的主机或端口。

最后核验：2026-08-05。当前本地 `app.openapi()` 生成 99 个 path templates、117 个 operations；精确 request/response 字段始终以 `apps/api/app/schemas/` 和运行代码为准。

## Health

| Method | Path | 说明 |
| --- | --- | --- |
| GET | `/health` | FastAPI 直接健康检查 |
| GET | `/api/health` | 同源代理和容器健康检查 |

## Imports

| Method | Path | 说明 |
| --- | --- | --- |
| POST | `/api/imports/preview` | multipart 上传并返回识别、preview 和 warnings |
| GET | `/api/imports/{import_id}` | 查询 preview、Draft 校验和、到期时间和任务状态 |
| DELETE | `/api/imports/{import_id}` | 只清理已过期且未提交的 preview/Draft，其他状态返回 409 |
| GET | `/api/imports/{import_id}/source-artifacts` | 查看 source artifact 元数据 |
| GET | `/api/imports/{import_id}/warnings` | 查看导入 warning |
| POST | `/api/imports/{import_id}/commit` | 幂等排队；queued/processing 返回 `202`，committed 返回 `200` |
| GET | `/api/imports/{import_id}/status` | 查询阶段、百分比、消息进度、结果或错误 |
| GET | `/api/imports/active` | 返回 queued、processing 和待处理 failed 任务 |

2026-11-11未部署增量：canonical提交持有独立PG事务租约，旧心跳不能触发
并行重放。inline入口发现已processing时返回原202，不重置执行身份；
真正的执行租约冲突返回409 `IMPORT_ALREADY_PROCESSING`，提示核对任务状态，
不将原任务置为failed。无新接口或migration，详见
[导入合同](system/ADAPTIVE_IMPORT_CONTRACT.md#bounded-stale-recovery-and-canonical-lease--worktree-follow-up-2026-11-11)。

Adaptive JSON / Markdown：

| Method | Path | 说明 |
| --- | --- | --- |
| POST | `/api/adaptive-import/sessions` | 有界上传 JSON/Markdown，分析 grouping、Family 与 Profile match；最多 500 文件、每文件 500 MiB、session 总计 512 MiB；重型分析按固定内存余量 + 输入总量 × `UPLOAD_ANALYSIS_MEMORY_FACTOR`（默认 32）准入，内存不足返回可重试 429 |
| GET/DELETE | `/api/adaptive-import/sessions/{id}` | 恢复 session，或明确取消并清理其临时来源 |
| PUT | `/api/adaptive-import/sessions/{id}/groups` | 在任意未提交可恢复状态确认或调整 InputGroup；每个来源必须且只能出现一次 |
| POST | `/api/adaptive-import/sessions/{id}/reanalyze` | 使用当前 Analyzer 恢复并重建未提交 session 的 Family/Profile resolution |
| PUT | `/api/adaptive-import/sessions/{id}/artifacts/{artifact}` | 原位替换一个 session 临时来源，保留 Group 身份并自动重新分析 |
| GET | `/api/adaptive-import/sessions/{id}/archives/{artifact}?offset=0&limit=100` | 读取 ZIP 摘要和成员分页（每页最多 500）；仅 ZIP source artifact 有效 |
| PUT | `/api/adaptive-import/sessions/{id}/archives/{artifact}` | 用 `expected_version` 乐观并发版本保存成员 conversation/attachment/excluded 分类及附件所属 Markdown 文档 |
| DELETE | `/api/adaptive-import/sessions/{id}/groups/{group}` | 从本次导入排除一个 Conversation Group；拒绝删除最后一个 Group |
| POST | `/api/adaptive-import/sessions/{id}/families/{family}/mapping/preview` | 对完整 Family normalization/validation，并返回 canonical sample |
| POST | `/api/adaptive-import/sessions/{id}/families/{family}/mapping` | 保存 VERIFIED Learned Profile/Revision 并重建 ImportPlan |
| POST | `/api/adaptive-import/sessions/{id}/families/{family}/profile` | 为 AMBIGUOUS Family 明确选择候选 revision |
| GET | `/api/import-formats` | 列出 Built-in 与 Learned Profile |
| PATCH/DELETE | `/api/import-formats/{profile}` | 重命名、启停或删除 Learned Profile；Built-in 拒绝修改 |
| GET | `/api/import-formats/{profile}/revisions` | 查看不可变历史 revision |

产品导入只有 Adaptive JSON / Markdown 与 `.cr` archive 两类入口。CanJSON v1/v2 与原生 Chat Reader 格式是 Built-in Profile；单 Markdown 是正式 source mode。Adaptive Import 另接受受限的 conversation-export/generic Markdown ZIP；ZIP 成员预览、分类、路径安全、附件身份和边界见 [Adaptive Import ZIP Contract](system/ADAPTIVE_IMPORT_ARCHIVE_CONTRACT.md)。该 ZIP 功能目前是本地源码候选，不代表已发布。Import Profile 不保存正文，匹配结果会解释 hard requirements、semantic guards、compatibility 与 drift。READY 后仍使用现有 `/api/imports/{id}/commit` durable commit contract。

ZIP 替换的 `classification_version` 单调递增；旧预览提交返回
`ARCHIVE_CLASSIFICATION_STALE`（409）。可编辑会话的分类/替换/读取目录与 canonical
入队串行，但状态轮询和分析中的取消不等待 worker 的 ImportRecord 锁。
数据库已确认提交、仅响应读取失败时返回 500
`SOURCE_REPLACEMENT_RESPONSE_UNCONFIRMED` 或
`ARCHIVE_CLASSIFICATION_RESPONSE_UNCONFIRMED`；必须先重新读取会话/目录，
不能假设没有保存并盲目重试，已经提交的新源文件不会因此被删除。

已随 50f6de4 发布（2026-10-19）：gzip 来源识别/CanJSON 解析在累计展开超过
压缩大小与重型阈值的较大值后，按展开量复查内存余量；不是只看上传大小。
资源不足/未知时，预览及同步分析返回已有 `UPLOAD_MEMORY_PRESSURE` 429，
附 `Retry-After: 15`，不误报格式漂移。初始后台分析明确失败并保留来源，
可通过原 task retry 重新执行；不新增路由、字段或自动重试循环。
详见[压缩输入合同](system/ADAPTIVE_IMPORT_CONTRACT.md#compressed-input-expansion-admission--released-2026-10-19)。

## Conversations

| Method | Path | 说明 |
| --- | --- | --- |
| GET | `/api/conversations` | 会话列表；`scope=history` 只返回未归类或归属已归档 Project 的 active 会话 |
| GET | `/api/conversations/{id}` | 会话详情 |
| PATCH | `/api/conversations/{id}` | 重命名或修改 active/archived 状态 |
| DELETE | `/api/conversations/{id}` | 不可恢复硬删除；同事务删除关系，仅在无真实引用时删除 AssetObject |
| POST | `/api/conversations/merge` | 按请求顺序排队非破坏式合并，返回 `202 BackgroundTaskRead` |
| GET | `/api/conversations/merge/requests/{request_key}` | 本人原合并请求的只读回执；返回 `{found, task}`，不排队或重试（已包含于 accepted source `f3b331a`） |
| POST | `/api/conversations/{id}/split` | 从连续消息范围创建新会话 |
| POST | `/api/conversations/{id}/split-workspace/preview` | 校验并预览 range/boundary/discrete 拆分计划，不写数据 |
| POST | `/api/conversations/{id}/split-workspace` | 兼容执行路径；创建一个或两个新会话，来源不变。可选 `Idempotency-Key` 只在新 schema/API 中受支持 |
| POST | `/api/conversations/{id}/split-workspace/requests` | 新 API 的幂等执行路径；必须带 1–128 字符 `Idempotency-Key`，相同键及规范化载荷重放原回执，载荷不同返回 409 `SPLIT_IDEMPOTENCY_CONFLICT`。旧 API 返回 404，不回退为无保护写入 |
| PATCH | `/api/conversations/{id}/pin` | 修改全局置顶 |
| PUT | `/api/conversations/{id}/placement` | 单事务跨 Project/未分类移动或同区间隔排序，支持 revision 冲突检查 |
| GET | `/api/conversations/{id}/events` | 管理和编辑事件 |
| GET | `/api/conversations/{id}/messages` | 消息分页列表 |
| GET | `/api/conversations/{id}/message-window` | 消息窗口；支持 offset、limit、anchor message/order key |
| GET | `/api/conversations/{id}/reader-turn` | 返回 anchor 所在完整阅读轮次、全部 RenderBlock 及相邻轮次 anchor；不截断正文 |
| GET | `/api/conversations/{id}/dialogue-index` | 轻量对话索引，不返回完整正文 |
| GET | `/api/conversations/{id}/toc` | canonical heading TOC；支持 message、offset、limit、max level、role、q 和 order key 范围 |
| POST | `/api/conversations/{id}/exports` | 统一导出；Markdown/CanJSON 返回流，`.cr` 返回后台任务 |
| POST | `/api/conversations/{id}/auto-clean` | 排队清理历史 assistant 思考/搜索前缀 |

## Messages

| Method | Path | 说明 |
| --- | --- | --- |
| GET | `/api/messages/{id}` | 消息详情 |
| PATCH | `/api/messages/{id}` | 编辑正文；`save_mode=create_version` 默认创建版本，`replace_current` 仅允许覆盖 v2+ |
| GET | `/api/messages/{id}/blocks` | 当前版本 RenderBlock 分页 |
| GET | `/api/messages/{id}/versions` | 版本历史 |
| PUT | `/api/messages/{id}/current-version` | 持久化选择该单消息的当前版本，不复制版本 |
| DELETE | `/api/messages/{id}/versions/{version_id}` | 永久删除 v2+；删除当前版本时自动回退，v1 永久保护 |
| POST | `/api/messages/{id}/versions/{version_id}/restore` | 基于历史快照创建恢复版本 |
| POST | `/api/messages/{id}/split` | 兼容接口：按字符 offset 拆分消息；当前 Reader 不提供该入口 |
| POST | `/api/messages/merge` | 合并相邻、同 role 消息 |

当前版本选择和版本删除响应包含 `derived_status` 与可选
`derived_job_id`。正文提交后立即返回；搜索和章节目录通过现有
`conversation_derived_rebuild` 后台任务更新。

## Projects

| Method | Path | 说明 |
| --- | --- | --- |
| GET | `/api/projects` | Project 列表 |
| POST | `/api/projects` | 创建 Project |
| PATCH | `/api/projects/{id}` | 重命名、置顶或归档 Project |
| GET | `/api/projects/{id}/conversations` | Project 会话列表；支持 `sort`、`direction`、`limit`（1–5000）与 `offset`，Web 列表分 100 项加载 |
| POST | `/api/projects/{id}/conversations/{conversation_id}` | 兼容接口；将会话移动到该 Project |
| DELETE | `/api/projects/{id}/conversations/{conversation_id}` | 移回内部 Inbox/Conversation history |
| PATCH | `/api/projects/{id}/conversations/{conversation_id}/pin` | Project 内置顶 |
| POST | `/api/conversations/{id}/projects/{project_id}` | conversation 侧兼容加入接口 |
| DELETE | `/api/conversations/{id}/projects/{project_id}` | conversation 侧兼容移出接口 |
| PUT | `/api/conversations/{id}/project` | 单归属移动；`project_id=null` 移回 history |
| PUT | `/api/projects/order` | 更新 Project 自定义顺序 |
| PUT | `/api/conversations/order` | 更新未分类 Conversation 自定义顺序 |
| PUT | `/api/projects/{id}/conversations/order` | 更新 Project 内 Conversation 自定义顺序；最多 500 个 ID，项目 custom 顺序固定 canonical ascending，不接受反转语义 |
| POST | `/api/projects/{id}/recent` | 更新 Project 最近阅读时间 |

Project 列表支持 `sort=recent_read|updated|created|title|conversation_count|custom` 与 `direction=asc|desc`。Conversation 列表和 Project 内列表支持 `sort=recent_read|updated|created|imported|title|message_count|custom`；置顶项始终优先。

## Background Tasks

Attachment-bundle tasks (`markdown_bundle`, `canjson_bundle`) use one PostgreSQL
snapshot and verify the actual copied object bytes. Failures return stable task
errors `ATTACHMENT_EXPORT_INTEGRITY`, `ATTACHMENT_EXPORT_LIMIT`,
`ATTACHMENT_EXPORT_STORAGE_UNAVAILABLE`, `ATTACHMENT_EXPORT_SOURCE_UNAVAILABLE`,
`ATTACHMENT_EXPORT_ACCOUNT_UNAVAILABLE` or `ATTACHMENT_EXPORT_ASSET_UNAVAILABLE`.
The export panel and Task Center translate these into recovery guidance. The
existing task retry and export regeneration endpoints remain unchanged; retry
reads a fresh snapshot. No partial-success artifact is published on corruption.

| Method | Path | 说明 |
| --- | --- | --- |
| GET | `/api/tasks/active` | 返回 active 与保留期内 terminal 的 import/merge/export/cleanup/noise-review 等任务；噪声审查通过 `parent_task_id` 关联导入 |
| GET | `/api/tasks/{job_id}` | 查询统一任务阶段、进度、结果或错误 |
| POST | `/api/tasks/{job_id}/retry` | 重试 failed 任务 |
| POST | `/api/tasks/{job_id}/cancel` | 取消 queued/processing conversation merge；完成或不支持的任务返回 409 |

Context回传恢复追加（2026-11-11工作区，未部署）：failed `context_return`
可带`result.context_return_recovery={action,reason,conversation_id}`；
action为`retry|update_files|open_list`，目标只在确认当前任务所有者仍拥有未删除
对话时返回，否则null。GET不修改任务或扫描/解压来源，只核对现有代次、
精确私有输入生命周期及单文件元数据。POST retry在任务锁内重新检查：
过期/已释放410，其余需调整409；不重置attempt、延长TTL或覆盖更新后的文件。
有效的临时失败仍显式重试同一任务。执行阶段的SHA/格式/权限/代次检查不省略。
旧响应不含此可选字段仍可读；确定无效/超限/过期错误不推荐盲目重试。

个人／系统归档预检的任务详情同时返回临时输入当前的 `artifact_available` 和
`expires_at`，与归档历史使用相同服务；文件移除或过期不改变任务已完成的事实，
但不再显示为可用于新的恢复。读取仍受当前账户归属限制，不返回物理存储路径。

Conversation merge 兼容性检查点（2026-10-09；当时尚未部署）保留可选的
`Idempotency-Key` 请求头；非空 key 最长 200 字符。相同账户/key 绑定解析后的
原 conversation ID **顺序**、title 与 project ID。相同请求返回最早保留的任务，
包括 queued、processing、cancelling、committed、failed、cancelled；失败或取消
不会通过重复 admission 静默重开。字段不同返回 `409 MERGE_REQUEST_CONFLICT`。
原回执读取先于当前源对话、项目和消息上限校验；明确的新 key 仍可创建新的合并。
PostgreSQL 使用账户/key 事务 advisory lock 串行化 admission；本地并发验收未运行。

`GET /api/conversations/merge/requests/{request_key}` 的 key 长度为 1–200 字符。
只读查询当前账户的保留任务：存在时 `found=true` 并返回正常 `BackgroundTaskRead`，
不存在时 `{found:false, task:null}`。不返回原 payload、key 或物理路径，不校验源内容
是否仍存在；读取不受 Task Center active-result 窗口限制，但仅在原任务记录仍存在
时可恢复。失败读取不能当作不存在，恢复也不自动 POST；现有任务 retry/cancel
和源内容保留语义不变，无 migration。实现与验收边界见
[合并审查](execution/ux-audit-merge-admission-2026-10-09.md)、
[保留合同](system/RETENTION_CONTRACT.md)和
[当前发布记录](execution/FEATURE_RELEASE_2026-10-19.md)。

## Search And TOC

`GET /api/search` 接受 `q`、`limit`、`offset`、`conversation_id`、`project_id`、`document_type`、`role`、`status_scope`、`date_from` 和 `date_to`。`document_type` 使用 `conversation`、`message`、`heading`、`code`、`annotation` 或 `attachment`；heading/code/annotation 结果返回目标字段以支持精确定位。全局／仅项目查询按 message hash 折叠，`occurrence_count` 表示出现的会话数；传入 `conversation_id` 后，不同消息即使正文相同也各有结果、独立目标和分页项，单条消息的多个命中仍使用 `matches`。

substring 中的 `\`、`%`、`_` 是字面字符，不是用户可用的 LIKE 通配符。
正文 `matches` 的 `match_start/match_end` 是 canonical `RenderBlock.plain_text`
的 Unicode code point 左闭右开范围，`quote` 等于原文切片，带
`block_index/render_block_id`；每结果最多 100 条，超过时
`matches_truncated=true`。顶层目标字段跟随首条正文命中；响应的
`offset/total/has_more` 描述结果文档分页。
附件增加可选 `attachment_id`、`attachment_display_name`，用于打开文件面板；
批注继续返回 `annotation_id` 与保存锚点。二者的摘录均不是正文偏移，
`matches` 为空。该可加字段合同不要求重建已有索引或迁移数据；本批源码尚未提交部署，
验证边界见[首批记录](execution/SEARCH_CORRECTNESS_2026-10-27.md)与
[当前对话／离线跟进](execution/SEARCH_RECALL_OFFLINE_2026-10-27.md)。

`POST /api/search/reindex` 重建 canonical 搜索文档，受当前认证 middleware 与
`ownership_scope` 约束：指定对话必须归属当前账户且未删除，未指定时仅重建该账户的
未删除对话。不是无认证的全库管理入口，Share token 不授予此权限。

TOC 使用 `GET /api/conversations/{id}/toc`。返回 heading 带 message id、block index、level、title、anchor 和顺序信息，并支持 `message_id`、`max_level`、`role`、`q`、`order_key_from`、`order_key_to`、`offset` 和 `limit`。

Owner 可通过 `POST /api/conversations/{id}/toc/refresh` 手动排队目录更新任务：

```json
{
  "refresh_dialogue_index": true,
  "refresh_section_toc": true,
  "section_scope": "current_conversation"
}
```

- `refresh_dialogue_index` 与 `refresh_section_toc` 至少选择一项，否则返回 `422`。
- `section_scope` 为 `current_conversation`（默认）或 `all_conversations`；仅影响章节目录重建。
- 返回 `202 BackgroundTaskRead`，可由 `/api/tasks/{job_id}` 查询进度。请求可携带 `Idempotency-Key`，同 key 的活动或已完成任务不会重复创建。
- 对话目录是当前 canonical 消息的实时投影；任务完成后客户端重新获取该索引。章节目录是 Heading 派生表，由 worker 从 current MessageVersion 的 heading RenderBlock 重建。
- 该派生操作不提升 Conversation revision，不创建 MessageVersion，也不改变阅读位置。

消息编辑补充接口：

| Method | Path | 说明 |
| --- | --- | --- |
| POST | `/api/messages/{message_id}/tasks/{task_key}/toggle` | 立即切换当前 Owner Reader 中的 GFM 任务；校验 `base_version_id`，v1 创建 v2，v2+ 覆盖当前版本，返回局部消息编辑投影 |

任务 key 来自 canonical block builder 的稳定元数据，不使用当前可见序号；Share、Offline 和附件 Markdown 预览不调用该写接口。

## Reading

阅读位置由服务端身份解析器绑定到已验证的账户 UUID，客户端不能提交身份字段。当前客户端写入 `anchor_data.position_mode=block-relative-v2`，包含 block id/index、version id、order key、scroll ratio、block 内像素及字符偏移；恢复按 `block_id -> block_index/message_id -> order_key -> scroll_ratio` 降级，并继续读取 v1。重新进入会话时直接请求包含保存 message 的完整 `reader-turn`。Share 的本机位置继续独立保存。

| Method | Path | 说明 |
| --- | --- | --- |
| GET | `/api/conversations/{id}/reading-position` | 获取阅读位置 |
| PUT | `/api/conversations/{id}/reading-position` | 保存 message/block/scroll offset |
| POST | `/api/conversations/{id}/reading-position/sync` | 按基础 revision 幂等同步，返回 applied/conflict 及服务器位置 |
| POST | `/api/conversations/{id}/recent` | 记录最近打开 |
| GET | `/api/recent-items` | 最近项目，仅 active 会话 |

最近打开 POST 不是幂等接口：每次重复请求都会增加 `open_count`，但不推进
conversation 的 canonical `offline_revision`。响应中的 `conversation` 是
`ConversationListItem` 摘要，不含完整详情的 `render_version/content_hash`。
阅读位置保存可更新最近阅读时间／进度，但不增加既有打开次数，也不推进内容版本；
向前或向后阅读均有效，进度不能简单取最大值。客户端按较新时间比较同版本的
阅读字段，遇到较新内容版本则重新 GET 完整详情，不将摘要充当详情或自动重发
丢失响应的 POST。未知结果及 mounted-visit 边界见[用户流程](system/USER_FLOWS.md)。
这些是既有服务合同及本地客户端修复，没有新增接口或 migration。

位置读响应增加 `revision`。同步请求为 `{operation_id, base_revision, position}`；
`position` 沿用既有写入字段，anchor JSON 上限 64 KiB。相同账户/operation 重试
返回原回执；同 ID 改内容或会话返回 409。过期基础版本且内容不同返回 conflict，
不覆盖服务器位置；同值无需新增 revision。客户端只有收到相符回执才删除 outbox。
既有 GET/PUT 保持兼容；普通用户不能同步其他用户的位置或读取其回执。

会话生命周期和归属：

| Method | Path | 说明 |
| --- | --- | --- |
| POST | `/api/conversations/{id}/archive` | 软归档并从 active 列表移除 |
| POST | `/api/conversations/{id}/unarchive` | 取消归档并恢复项目归属 |
| DELETE | `/api/conversations/{id}` | 兼容单项硬删除接口；产品批量/列表删除使用后台有序任务，无 Trash/restore |
| PUT | `/api/conversations/{id}/placement` | 单事务跨 Project/未分类移动或同区排序，支持 revision 冲突检查 |

单会话菜单继续使用已有 placement PUT，发送 `target_project_id`（项目 UUID 或
`null`）、`target_section: "normal"` 和 `expected_offline_revision`；它不发送排序锚点。
版本不符返回 409，不可用目标或非 active 会话返回 422。成功响应含 conversation
摘要、实际 placement 和计数；同项目无锚点操作保留置顶、顺序和 revision。
`target_project_id: null` 明确移到内部默认项目；这是已有合同，没有新增协议或 migration。

普通 conversation GET 的 `project_id/project_name: null` 同时用于默认项目和
已归档项目，不能单凭这两个字段判断关系已物理移入默认项目。未知移动结果的
客户端核对只读当前 conversation；GET 不是上次 PUT 的回执，也不是其未提交的证明。
再次移动必须由用户明确选择并携带新读到的 revision；客户端不自动重发。
当前交互与生命周期边界见[用户流程](system/USER_FLOWS.md)。

## Shares

The current Share contract is public-by-link by default. Creation accepts an
optional `share_password` that is independently hashed and never creates an
owner session. Password-protected Shares unlock through
`POST /api/shared/{token}/unlock`, which issues only a Share-scoped HttpOnly
credential; changing or removing the password revokes prior unlock sessions.
All shared data and attachment routes continue to re-check token, scope,
expiry and revocation, and cannot call private owner APIs.

管理端接口：

| Method | Path | 说明 |
| --- | --- | --- |
| POST | `/api/conversations/{id}/shares` | 创建 full/selected 分享；原 token 只在创建响应返回 |
| GET | `/api/conversations/{id}/shares` | 列出该会话的分享记录，不返回原 token |
| GET | `/api/shares` | 本人分享分页；`status=all/active/expired/revoked`、`conversation_id`、`q`（对话/分享标题）、`offset`、`limit`（1–100，默认 20）；返回 items/total/has_more，含来源标题和状态 |
| GET | `/api/shares/{share_id}` | 本人分享的最新设置（含 `settings_revision`）；无权限和不存在均为 404，响应禁止缓存 |
| PATCH | `/api/shares/{share_id}` | 更新标题、描述、过期时间或分享选项 |
| POST | `/api/shares/{share_id}/revoke` | 撤销分享 |
| POST | `/api/shares/revoke-batch` | `share_ids` 为 1–100 项；按账户逐项提交，返回 `revoked/not_found/failed`，重复 ID 去重，重试不重复撤销事件 |

上述管理接口按服务器认证的账户及对话归属隔离；Root 的本人列表也不包含
其他账户。汇总查询不公开，响应使用 `Cache-Control: no-store`。撤销优先于过期
状态；归档对话仍在本人范围内。不存在和无权访问的批量目标均返回 `not_found`。
关闭分享策略后，本人列表与撤销继续可用；既有公共端点的策略检查保持不变。

PATCH 只处理明确提交的字段，支持清空标题/说明/有效期/密码，以及
`scope`、`selected_message_ids`、`include_toc/metadata/description/annotations/notebook`
和 `allow_export`。切换为整个对话时清空 selected IDs；所选消息必须是该对话
未删除消息，按有界批次校验。已撤销分享不能编辑或恢复。更新不会生成新 URL。
批量撤销逐项事务提交，失败项回滚；重复或并发撤销只记录一次事件。

设置响应包含不透明的 `settings_revision`，新编辑器以 `base_revision` 随 PATCH
提交。摘要只覆盖可编辑设置、密码版本、身份和撤销状态，不包含密码或其哈希，
也不含访客访问计数／时间。读取公开分享不会制造编辑冲突。更新在归属检查后
取得 Share 行锁并重新加载已缓存的 ORM 对象，再比较基础版本；过期版本返回
409，`detail={code: "SHARE_SETTINGS_CHANGED", message: ...}`，不会写入或记录
更新事件。已撤销目标返回 410，不能重新启用。旧客户端未提供基础版本时继续
按明确字段更新；此兼容路径没有并发版本保护。Share URL 和 token 语义不变，
不需要数据库迁移。

Web 只提交用户实际更改的字段。冲突保留草稿，读取最新设置并展示差异，允许
确认放弃草稿，或合并本人更改后再次确认保存；没有自动覆盖或自动重放。
失败项重试按 ID 合并反馈，保留其他未完成项；筛选结果缩小时自动回到有效页。

公开分享采用轻量 bootstrap、完整轮次正文和 token 约束兼容分页，不允许通过分享 token 调用内部 conversation/message API：

| Method | Path | 说明 |
| --- | --- | --- |
| GET | `/api/shared/{token}` | Share 与 conversation 元数据，不包含完整消息和 TOC |
| GET | `/api/shared/{token}/message-window` | 30 条消息窗口，支持 `anchor_message_id` |
| GET | `/api/shared/{token}/reader-turn` | token/scope 约束下返回完整阅读轮次与相邻 anchor |
| GET | `/api/shared/{token}/dialogue-index` | 分页对话索引，支持围绕目标消息加载 |
| GET | `/api/shared/{token}/toc` | 当前消息或指定范围的章节目录 |
| GET | `/api/shared/{token}/messages/{message_id}/blocks` | 授权消息的 RenderBlock 分页 |
| GET | `/api/shared/{token}/annotations` | include flag 允许时读取批注 |
| GET | `/api/shared/{token}/notebook` | include flag 允许时读取精选笔记 |

所有分页接口都会重新验证 token、有效期、撤销状态和 `selected_messages` 范围。Share 阅读位置只保存在访问浏览器的 localStorage，不写入服务器。

## Preferences

| Method | Path | 说明 |
| --- | --- | --- |
| GET | `/api/preferences` | 获取主题、语言、正文宽度、Markdown 间距、字号、TOC 与列表排序偏好 |
| PATCH | `/api/preferences` | 更新外观或 Conversation/Project 排序模式与方向 |
| POST | `/api/preferences/sync` | 按字段基础版本幂等同步账户偏好，返回已应用字段、冲突字段及当前版本 |

`reader_width_mode` 支持 `compact / standard / wide`；`reader_density_mode` 支持 `compact / comfortable / large`，界面语义为 Markdown 间距；`reader_font_size_px` 范围为 15-22，默认 17。客户端不能提交 `subject_key`；当前服务端身份固定解析为 `local:default`。

## Export

| Method | Path | 说明 |
| --- | --- | --- |
| GET | `/api/conversations/{id}/exports/markdown` | 流式 Markdown v2；支持 metadata、versions、annotations、notebook、message ids 和 TOC 模式 |
| GET | `/api/conversations/{id}/exports/canjson` | CanJSON v2 的 `.canonical.jsonl` 下载，支持 metadata、versions、annotations、notebook、source refs、message ids。`compression=gzip` 生成[按当前解压倍率写出的 `.canonical.jsonl.gz`](system/ADAPTIVE_IMPORT_CONTRACT.md#canjson-gzip-round-trips) |
| POST | `/api/conversations/{id}/exports` | Markdown/CanJSON 选区直下使用 JSON 请求正文。`background=true` 与请求键用于后台生成，附件包和 Context 包走后台 |
| GET | `/api/conversations/{id}/export` | 兼容 Markdown 与 Canonical JSON v1。`include_versions=true` 包含历史正文，v1 JSON 保留各版本的渲染块 |
| POST | `/api/system/archive/exports` | 生成系统 `.cr v6` 与当前配置扩展；包含无凭据账户身份、历史附件、个人数据与配置；可选择 archived |

对话产品 UI 默认导出 Context Package，并保留 CanJSON/Markdown；附件独立选择。Context 始终排队生成 `.context.zip`，可携带完整范围的已保存 Current/Index；部分范围导出排除接续文件。manifest 分开记录 conversation/asset completeness，Raw 使用 canonical JSONL v2 并包含批注定位必需的历史版本。其他格式继续提供流式文件或附件 Bundle；metadata-only 保留附件记录。完整合同见本页 Context 节及 [Context Package](system/CONTEXT_PACKAGE_CONTRACT.md)，应用备份见 [Data Archive](system/DATA_ARCHIVE_CONTRACT.md)。

直接下载的 CanJSON v2 文件名以 `.canonical.jsonl` 或 `.canonical.jsonl.gz` 结尾。`conversation.canjsonl` 是 ZIP 内部入口文件。需要保留包内资源及其引用时应上传完整 ZIP。选区、目录和笔记引用规则见[按消息范围导出](system/USER_FLOWS.md#exact-export-selection)。

附件：

| Method | Path | 说明 |
| --- | --- | --- |
| GET | `/api/capabilities` | 上传、scanner provider、未扫描策略、基础/复杂预览和最大文件大小 |
| POST | `/api/conversations/{id}/attachment-upload-sessions` | 创建有期限的普通上传 session，可绑定目标消息/base version |
| POST | `/api/attachment-upload-sessions/{id}/items` | 分块落盘上传一个最长 1 GiB 的暂存项；大附件使用独立 staging 槽位，繁忙时快速返回可重试 429；成功返回 MIME/hash/大小/scan 状态 |
| GET | `/api/attachment-upload-sessions/{id}` | 查询 session 与多文件项状态 |
| DELETE | `/api/attachment-upload-sessions/{id}/items/{item_id}` | 取消并清理暂存项 |
| GET/POST | `/api/conversations/{id}/attachments` | 列出当前对话文件；或显式将已上传暂存项提升为未放置 Attachment |
| PATCH/DELETE | `/api/conversations/{id}/attachments/{attachment_id}` | 修改显示名；或删除没有任何版本引用的对话级 Attachment |
| GET | `/api/attachments/{id}` | Owner 附件 metadata 与受控 content/download URL |
| GET/HEAD | `/api/attachments/{id}/content` | 权限校验、`Range: bytes=start-end`、nosniff 和主动内容隔离 |
| POST | `/api/attachments/{id}/derivatives/text_extract` | 排队生成受限 UTF-8 文本派生物并同步附件搜索索引 |
| GET/HEAD | `/api/attachments/{id}/derivatives/text_extract/content` | 派生文本的受控内容与 Range |
| GET | `/api/shared/{token}/attachments/{id}` | Share 范围内的附件 metadata |
| GET/HEAD | `/api/shared/{token}/attachments/{id}/content` | Share 范围内的附件内容与 Range |

源码编辑器上传时，文件先通过上传 session 和 Attachment finalize 接口成为当前对话 Attachment；消息保存只提交已存在的 `cr-asset://` 引用和 occurrence 声明。非空 `upload_item_ids` 返回 409/422，保存不会再次读取或移动文件。响应包含当前 message/version、render blocks、occurrences 和 conversation attachment summary；搜索、TOC、统计和摘要在 commit 后异步重建。

## Offline Library

| Method | Path | 说明 |
| --- | --- | --- |
| GET | `/api/offline/catalog` | 返回 catalog revision、conversation `revision` 与包含附件的估算大小 |
| POST | `/api/offline/packages` | 排队生成单个 conversation 离线包；新请求不再接受 project/all；`asset_mode=none|small|all` |
| GET | `/api/offline/packages/{package_id}` | 查询 artifact 元数据 |
| GET | `/api/offline/packages/{package_id}/download` | 下载 `.crpkg` |

`POST /api/offline/packages` 可提交 `known_revisions: {conversation_id: revision}`。服务器逐 conversation 与当前 catalog 比对，v3 `conversation-delta` 包只写新增或 revision 不同的 conversation；全部未变化时返回可安全导入的空增量。旧 v1/v2 包仍可由浏览器导入。

系统 `.cr v5` 从 `/api/system/archive/exports` 排队，轮询任务后下载；v4 系统档与旧对话级 `.cr` 仍可读取，但新对话导出 UI 不再生成旧 `.cr`。下载 artifact 默认生成完成后三分钟过期，Root 可设置 1–60 分钟；下载占用与关闭释放见本页导出生命周期接口。v5 将归档管理员关联目标 Root Admin，普通账户使用新 UUID 且须重设密码，正文/项目/Reader 归属一同更新。v4 的 `owner_mapping` 从来源 UUID（无归属用 `unowned`）映射到已有目标用户 UUID，不静默认领。校验失败为 400，映射参数格式错误为 422。个人导出/预检/新增恢复采用本页开头的 `/api/me/archive/*` 接口，系统恢复已接入任务和设置界面；当前边界见 [Data Archive Contract](system/DATA_ARCHIVE_CONTRACT.md)。

`format=markdown_bundle` 输出 Markdown 与相对 `assets/objects/<sha-prefix>/<sha256>` 文件；`format=canjson_bundle` 输出带附件对象路径的 CanJSON JSONL。两种 Bundle 只包含当前版本，并接受 `include_description`、`annotation_scope`、`notebook_scope` 与 `include_source_refs` 二级选项。当前不做附件内容秘密扫描；对象仍需通过状态、大小和 SHA-256 完整性校验，manifest 中 `excluded_object_count` 为兼容字段。

生产同源代理当前不承诺公开 `/api/openapi.json`。需要核验完整 schema 时，在受控环境调用 FastAPI `app.openapi()`，并与 `apps/api/app/schemas` 交叉检查。
# 2026-08-09 API Addendum

## Conversation editing

Create, insert and message PATCH validate that Markdown is nonblank without
trimming the accepted source. Leading/trailing whitespace and whitespace-only
edits round-trip through canonical source/version history; size checks and
transient-upload line validation use that original source. Titles/reasons retain
their existing normalization. This does not change block-builder paragraph
projection, historical blocks, endpoint shapes or migration state. See the
[fidelity audit](execution/ux-audit-manual-markdown-2026-10-09.md).

- `POST /api/conversations`: atomically create a titled conversation with a project and exactly two non-empty initial messages (`user`, then `assistant`).
- `POST /api/conversations/{conversation_id}/messages/insert`: body contains `anchor_message_id`, `position` (`before|after`), `mode` (`single|pair`), messages, and optional `expected_offline_revision`.
- `DELETE /api/messages/{message_id}?expected_offline_revision=N`: soft-delete the message and return the deleted message plus the post-mutation `conversation_revision`.
- `POST /api/messages/{message_id}/restore?expected_offline_revision=N`: undo a soft delete and return the restored message plus the post-mutation `conversation_revision`; repeating an already successful restore is idempotent.

All mutations are transactional and return `409` for an old conversation revision. No Trash endpoint or recovery list is added.

Message edit, task toggle, current-version selection and version deletion responses also include the post-commit `conversation_revision`; Web must use it as the next mutation's base revision.
# Archived project deletion (2026-08-12)

`DELETE /api/projects/{project_id}` permanently deletes a non-default archived Project container and returns `204`. Its conversations are atomically retained under the internal default/Unclassified project. Active or default projects return `422`; missing projects return `404`. The operation does not delete conversations, messages or attachments and requires no schema migration.

## Internal diagnostics (Release C/L)

`GET /api/internal/diagnostics` is an aggregate-only internal route. It returns
404 unless `ENABLE_INTERNAL_DIAGNOSTICS=true` and the direct API client is
loopback. Production Nginx deliberately returns 404 for the public path;
authorized operators use the SSH + API-container loopback boundary. The route
returns worker liveness, job/Import, artifact cleanup and storage aggregates
without instance/task IDs, filenames, raw paths, message content, tokens or
credentials. Responses are `no-store` and carry a server-owned request ID.
`/api/health` remains the separate, cheap public health-check route. See
`docs/system/OBSERVABILITY_CONTRACT.md`.

## Single-owner authentication (Release N)

When `AUTH_ENABLED=true`, every business API route is authenticated by default.
The explicit public allowlist is coarse health plus the minimal session flow:

| Method | Path | Contract |
| --- | --- | --- |
| GET | `/api/auth/session` | Returns authenticated state and a server-derived inactivity expiry; no-store. |
| POST | `/api/auth/login` | Accepts one password and issues a fresh HttpOnly opaque session cookie; generic failure and bounded backoff. |
| POST | `/api/auth/logout` | Revokes the current server session and clears cookies. |
| POST | `/api/auth/password` | Authenticated owner-only current/new/confirm password change; invalidates all sessions. |

The opaque session token is never stored as plaintext. It expires on exactly
48 hours of per-device inactivity and only authenticated requests can advance a
rate-limited server-side activity timestamp. Unauthenticated private business
routes return `401`; all authenticated, auth and shared-capability responses
are `Cache-Control: no-store`. Unsafe mutations require the configured same
origin. A Share token authorizes only its exact scoped public Share resources;
it is never a global owner or artifact bypass.

## Content cleanup review

Local source update (2026-10-23; no migration): a missing personal preference
means `thinking-summary-v1` is `DISABLED` in rule responses and excluded from new
scan snapshots. Explicit saved enablement and existing snapshots are retained.
Trial responses add `suppressed_by_exception` and `covered_by_other_rule` counts
and booleans on each sample; `matches` remains the raw match count. Uncertain
or example candidates use the existing protected confirmation flow and expose
`uncertain_or_example` in `protection_types`, separately from Markdown protection.
These additions do not change the rule language, decision/preview tokens,
offline formats or historical source. See the
[current contract](system/CONTENT_CLEANUP_CONTRACT.md).

All `/api/content-cleanup/*` routes remain inside the owner authentication
boundary. `GET/POST/PATCH/DELETE /rules` manage built-in and literal rule
revisions. Literal create/update accepts `matcher_mode` (`EXACT`, `NORMALIZED`,
`APPROXIMATE`) and `boundary_mode` (`ANYWHERE`, `WHOLE_LINE`, `BLOCK_END`).
`POST /rules/scan-existing` queues one low-priority scan of all active project
and unclassified conversations using a snapshot of enabled rule revisions.
`POST /scans` accepts current, selected-active or all-active scope;
archived conversations are rejected. A Source Editor selection additionally
sends `message_id`, `selection_start_offset` and `selection_end_offset` as one
all-or-none set. Offsets are server Unicode code-point offsets over the current
persisted MessageVersion; unsaved source is not accepted. Scan status and
occurrence preview are read separately, decisions are updated through
`PATCH /scans/{id}/decisions`, and `POST /scans/{id}/apply` revalidates current
MessageVersion authority before creating reviewed versions. Successful apply
and `DELETE /scans/{id}` both remove the scan and occurrence records.
Occurrence responses derive bounded context at read time; persisted scan rows
contain positions and identities, not copied message bodies. Occurrences also
return detector-versioned `match_mode` and evidence codes. All candidates
default to `KEEP` for ordinary hits or unselected `PROTECTED` for protected,
uncertain or example hits and require explicit review; confidence and similarity are
not part of the cleanup API.
## 2026-09-27 instance merge capacity policy

Root-only `GET /api/admin/features` and `PUT /api/admin/features` add an opaque
`revision`. PUT accepts optional `base_revision`; stale configuration returns
409 `FEATURE_POLICY_CHANGED`, without applying changes. Only provided fields are
updated. Legacy callers may omit the base, with no optimistic conflict guarantee.
See the [administration contract](system/ADMINISTRATION_CONTRACT.md#feature-policy-recovery-local-2026-10-07).

Both feature-policy responses include
`maximum_merge_message_count` (`0..2147483647`, default `1000`; `0` means no
business maximum). `1` is valid and rejects a merge containing more than one
active canonical message; the limit counts messages, not turns. This limit is
independent of import turn/message limits.
`POST /api/conversations/merge` counts active canonical Message rows across
the selected conversations before queueing and returns HTTP 422 when that
instance limit would be exceeded. The existing background-task response and
idempotency contract are unchanged for admitted merges.
# Settings completion additions (working tree, 2026-09-30)

- `GET /api/auth/capabilities`: authenticated effective feature policy and limits.
- `POST /api/auth/email-verification/request`: email/password-authenticated
  verification resend, 204 on delivery, 401 credentials, 409 ineligible,
  429 bounded retry, 503 mail unavailable. Does not establish a session.
- `POST /api/auth/email-verification/confirm`: token consumption; returns
  `{verified, approval_required}`. GET never consumes. Invalid/used/expired
  grants return 422. All mutations retain same-origin enforcement.
- `GET /api/admin/access`: current registration flags, SMTP discovery and opaque
  policy `revision`. `PUT /api/admin/access/registration`: optional `mode`, policy
  flags and `base_revision`; omitted fields are preserved. A stale base returns
  409 `REGISTRATION_POLICY_CHANGED`. Old mode-only clients remain compatible.
  SMTP configuration is required for an explicit enable-verification request.
  No-op/check operations do not record another success event. Details in the
  [authentication contract](system/AUTHENTICATION_CONTRACT.md#registration-policy-recovery-local-2026-10-07).
- Existing built-in noise-rule status PATCH now changes only personal
  enablement; other built-in configuration mutations return 403.

Migration: `20260930_0034`; see `system/AUTHENTICATION_CONTRACT.md` and
`system/CONTENT_CLEANUP_CONTRACT.md`. Deployed with `ad223cd` on 2026-10-02;
production mail delivery remains unavailable while SMTP is unconfigured.

Format sharing additions (migration `20260930_0035`, working tree):

- `GET /api/import-formats`: one row per available canonical identity, including
  `held`, `system_provided`, `published_revision_id`, effective current version
  and a safe full-family verification summary. Revisions are filtered by grant
  or current publication before matching and before listing.
- Existing personal PATCH changes only personal name/enablement. Legacy DELETE
  hides the personal entry and preserves grants/history. Relearning restores it.
- `GET /api/admin/import-formats?limit=30&offset=0`: Root Admin candidate page
  with safe revision configuration and validation counts; no sample content,
  source filename, original private name or conversation metadata.
- `PUT /api/admin/import-formats/{id}/publication`: explicit `{revision_id,name}`
  publishes a verified revision; `DELETE` on the same path withdraws public
  availability. Both are audited. Existing grants and admitted imports survive.

This format change uses migration `20260930_0035`; production deployment remains
a separate release step. See `system/ADAPTIVE_IMPORT_CONTRACT.md`.

Noise review safety/workspace additions (migration `20260930_0036`, working tree):

- `GET /api/content-cleanup/scans/{id}/groups`: paginated rule/conversation
  counts, selected counts and protected/conflict counts.
- `GET /scans/{id}/review`: paginated occurrence rows and total, filtered by
  `rule_id`, `conversation_id` and `selected_only`; old `/occurrences` remains.
- `PATCH /scans/{id}/decisions/filter`: `{decision,all_matching:true}` plus
  filters persists a decision across every matching page. Protected candidates
  cannot be deleted by individual or bulk requests.
- `GET /scans/{id}/preview`: complete before/after text, bounded message pages,
  impact counts and a token binding the selected occurrences and source versions.
- `POST /scans/{id}/apply`: optional `{preview_token}` for legacy compatibility;
  the Web supplies it after preview. Stale previews return 409. Explicit saved
  decisions are required, and completed conversation batches are not replayed.
- `POST /scans/{id}/rescan`: fresh scan of the original active conversations;
  the old selection is not silently moved to new source positions.

All paths above share the `/api/content-cleanup` prefix and account ownership
checks. Zero-match results remain readable until dismissed. Current single
head: `20261002_0042`. System promotion is explicit and revision-scoped.

Personal rule learning/exception additions (working tree, 2026-10-01):

- `POST /rules/trial`: configuration plus optional `rule_id`, `base_revision`
  and `conversation_id`; returns a bounded, non-mutating trial and a ten-minute
  account/configuration-bound preview token. Foreign resources return 404.
- `POST /rules/learn`: the trial input, `confirmed:true` and `preview_token`;
  creates a personal rule or appends an immutable revision. Stale configuration,
  expired token or edit-base conflict returns 409. Legacy explicit create/PATCH
  remains supported; PATCH accepts optional `base_revision`.
- `GET /rules/{id}/revisions?limit=20&offset=0`: entitled revision history, with
  the effective personal version first; unavailable private versions are excluded.
- `GET /scans/{id}/occurrences/{occurrence_id}/exception`: exact scope preview.
  `POST` to the same path requires `{confirmed:true,preview_token}` and saves
  an account-local exception idempotently, keeping this candidate unchanged.
- `GET /exceptions?limit=20&offset=0`: own paginated exceptions and total.
  `DELETE /exceptions/{id}` revokes only the current account's exception.

All paths share `/api/content-cleanup`. See the cleanup contract for trial
bounds and exact exception matching; no sample source is persisted by trials.

Literal precision correction (2026-10-25): trial/learn/configuration identity
preserve the exact `match_value`, including edge whitespace; the name alone is
trimmed, and all-whitespace rules are invalid. Existing saved revisions are not
rewritten. Trial `samples` adds `match_mode` and `evidence_codes`, keeps at most
ten samples and three per message, and interleaves the selected messages.
Counts still cover all hits within the existing bounded trial, not only the
returned samples. No regex, automatic deletion, broader matching budget,
protection bypass or schema change is introduced.

Local sampling correction (2026-10-26; not submitted or deployed): the first
ten matching messages in stable scan order each receive an example before
repeat examples are added. The ten-sample/three-per-message output limits
and counts over all scanned hits are unchanged.

Noise-rule publication additions (`20261001_0038`, working tree):

- Rule list/read responses include `revision_id`, `held`, `revision_held`,
  `system_provided` and `published_revision_id`. PATCH accepts
  `current_revision_id` for an explicitly selected entitled revision, plus
  `base_revision_id` for optimistic configuration edits. Trial/learn binds the
  same base UUID. Personal deletion hides the entry without destroying grants.
- Root-only `GET /api/admin/noise-rules?limit=30&offset=0` and
  `GET /api/admin/noise-rules/{id}/revisions?limit=20&offset=0` return paged safe
  candidate/configuration results. `PUT /{id}/publication` accepts
  `{revision_id,name}`; `DELETE /{id}/publication` withdraws it. Both are audited.
  Ordinary users cannot invoke these routes.
- `POST /api/adaptive-import/sessions/{id}/families/{family_id}/health` checks
  the owned session's pinned saved format against every group. It returns and
  persists per-group validation, revision and check time, without creating a
  format grant, revision or conversation. The session must remain recoverable.
  Source errors return failed group results; unknown format/session access and
  invalid lifecycle states fail explicitly. Source replacement invalidates the
  prior check. Mapping preview and learning share the same validator.

Preference sync additions (`20261001_0039`, working tree):

- GET/PATCH `/api/preferences` include `reader_default_focus`,
  `annotation_default_position` (`floating`/`docked`) and `field_revisions`.
  Subject identity is always the authenticated account; PATCH changes only
  explicitly submitted fields and increments the revisions of changed values.
- POST `/api/preferences/sync` takes `operation_id` (UUID), `changes` (one to
  twelve supported preference fields), and matching positive `base_revisions`.
  It returns that operation ID, `preferences`, `applied` and `conflicts` fields.
  An independent field applies even if another field conflicts. A stale field
  with the same value converges without another revision increment.
- Same account/operation/payload returns the stored receipt. Changed payload on
  the same operation returns 409. PostgreSQL serializes updates by account.
  Receipts and field revisions never use client wall time to resolve conflicts.


## Administrator directory and content inspection (current)

Root-only additions: `GET /api/admin/access/users/page` (q, state, limit, offset)
and `GET /api/admin/access/users/{id}`. Legacy array listing remains compatible.
Local extension (2026-10-07): status PATCH and approve/reject POST add `user`, the
complete account representation captured in the write transaction and returned
after successful commit. Original `id` and `status` remain. The response does not
relax approval, verification, Root-only access or deletion locks; no migration.
Deletion impact/confirmation retain their URLs; repeat keys return the same task,
including after deletion, and mismatched targets return 409. Pending deletion
blocks re-enabling the account. Task results include the target for Root re-entry.

`GET /api/admin/content/users/{id}/conversations/{conversationId}` returns
read-only metadata; `/reader-turn` hydrates the complete turn using administrator
attachment URLs; `/search` returns current-message matches with real anchors,
pagination and literal text matching. Content and attachment lists now audit
reads without requiring a nonempty query. Full contract:
[Administration](system/ADMINISTRATION_CONTRACT.md).
## 帮助与运行状态（2026-10-02，已部署）

- `GET /api/app-info`：已认证账户读取 API 语义版本与镜像构建 revision；未知为 null。
- `GET /api/admin/runtime-status`：仅 Root；返回有界 Worker/任务状态、存储完整性、
  最新系统备份/恢复结果与邮件是否配置。普通账户404，匿名401；不包含业务ID、
  路径、文件名、错误正文或凭据，失败指标显式 unavailable。
- 两者均 no-store；旧 health 响应和内部 loopback diagnostics 保持原边界。
  30秒可见性刷新、统计预算、隐私白名单及离线缓存语义见
  [Observability Contract](system/OBSERVABILITY_CONTRACT.md)。


## Context Continuation files (local migration, 2026-10-03)

Prefix: `/api/conversations/{conversation_id}/continuation`. Every operation
requires ownership of the target conversation. Foreign accounts receive 404;
lineage, file digests and revision IDs never grant access.
Writes refresh and lock the account before the conversation, so a request that
authenticated before disable/delete cannot commit new files after the account
became unavailable (401). Worker return application uses the same guard.

| Method | Suffix | Behavior |
| --- | --- | --- |
| GET | root | `generation`, selected `adopted_revision_id` and owned `pending_return_task_id` |
| PUT | `/files` | Multipart `base_generation` and Current and/or Index; returns `revision_id/generation` |
| GET | `/revisions?limit=30&offset=0` | Immutable saved snapshots with member presence; maximum limit 100 |
| GET | `/revisions/{revision_id}/members/{current\|index}` | Owner-scoped plain text; no-store and nosniff |
| POST | `/returns` | Multipart Context ZIP, `base_generation`, `idempotency_key`; returns 202 task ID/status |

Direct saves retain the other member and the latest three snapshots. Current is
UTF-8 Markdown up to 1 MiB; Index is a JSON object up to 8 MiB. Exact retries do
not create another snapshot. Stale bases return 409 `CONTEXT_BASE_CHANGED`.
Member reads return 404 `CONTEXT_MEMBER_NOT_FOUND` for an absent member and 409
for unavailable/corrupt stored bytes. No semantic validation or adoption is run.
The historical column name `adopted_revision_id` denotes the selected saved file
snapshot; it does not imply an adoption workflow.

Whole returns run through `context_return` on the existing worker. Only package
Continuation members are saved; missing members inherit saved files. Raw and
attachments are never imported or modified. Successful tasks return revision ID,
generation, updated members and `next_action=view_files`. Temporary ZIPs are
removed after success, with failed retry/expiry lifecycle retained. A reused
idempotency key with different bytes/options conflicts.

Legacy `/candidates` routes and subpaths are ownership-checked 410 tombstones
(`CONTEXT_CANDIDATE_FLOW_RETIRED`), excluded from OpenAPI. Queued historical
validation jobs fail with `CONTEXT_VALIDATION_RETIRED` and cannot be retried.
They are not supported APIs for new clients. Historical designs and their
superseding implementation evidence remain in the dated execution records.

### Context export options

`ExportRequest` supports `context_attachment_policy=include|metadata_only`
(default include) and `continuation_policy=auto|raw_only` (default auto).
Options are persisted in the queued request and included in its idempotency
identity. Metadata-only retains attachment references/digests without assets;
Context always produces `.context.zip` independently of attachment inclusion.

Auto includes available saved Continuation bytes with
`extensions.chat_reader_continuation_export.status=included_without_validation`.
Source coverage/trust/fingerprint claims are not rewritten or semantically checked.
Raw-only reports `omitted_by_request`; partial conversation exports omit derived
files to protect excluded history. Unavailable/corrupt optional objects fall back
to Raw-only. Publication checks source revision and selected-file generation.
New dedicated Context Raw uses canonical JSONL v2. Full details:
[Context Package contract](system/CONTEXT_PACKAGE_CONTRACT.md).

### Reader-local working drafts

Current/Index editor drafts are account-scoped Dexie settings, not server candidates
and not part of Context or Share exports. Editing retains text, base text and base
generation. History restoration and conflict resolution use the same direct PUT
with an explicit base; there is no force-write endpoint. The pending-edits recovery
ZIP includes these local drafts as actual Markdown/JSON members. That ZIP is a
manual recovery artifact, separate from `.context.zip` and `.cr`.
## 2026-11-05 candidate additions

See [current cross-module contract](system/COMPREHENSIVE_OPTIMIZATION_CONTRACT.md).
No production rollout is implied.

- `GET /api/auth/session`: additive `failure_reason`; remains check-only.
- Private responses: `X-Chat-Reader-User`, `X-Chat-Reader-Session-Expires`;
  rejected sessions add `X-Chat-Reader-Auth-Reason`. These do not replace cookies.
- `GET /api/adaptive-import/sessions?limit=20&offset=0`: owner-scoped pending
  decisions, availability/expiry, bounded pages; no mutation on resume.
- `GET /api/search`: adds `notebook`/`description` document types, `tag_id`,
  `duplicate_of`; existing query/filter/ranking semantics remain.
- Share POST accepts optional `Idempotency-Key`; read-only
  `GET /api/conversations/{id}/share-creations/{key}` recovers a creation receipt.
  Preview reports whole-notebook scope and bounded preview/truncation.
- Archive previews declare `personal_collections_included` and `excluded_data`;
  `.cr` optional `user_features_version:1` retains old format readers.

### Recovery consistency additions (uncommitted, 2026-11-05)

- Pending-import list/detail: `source_status`, `draft_status`, `can_import`,
  `allowed_actions`; an expired draft can coexist with retained originals.
- `POST /api/adaptive-import/sessions/{id}/rebuild-preview` with
  `{ "expected_updated_at": "<observed session timestamp>" }`: 202 queues an
  explicit mapping-preserving rebuild; 409 means refresh and review, not replay.
  Existing ownership, import policy, source validation and worker admission apply.
- Personal preflight task result: `personal_collection_counts`,
  `collection_capacity` (`collection/current/incoming/limit`) and `can_restore`.
  `PERSONAL_COLLECTION_CAPACITY` is a 409 business rejection, not corrupt input.
- Attachment batch download: same key/normalized selection returns the original
  job across statuses; a different conversation/selection is 409. Retry failed
  tasks or regenerate expired artifacts through their existing explicit actions.
# Unreleased ordinary-export recovery — 2026-11-10

- `POST /api/conversations/{id}/exports?background=true`: existing
  `ExportRequest` for `markdown_v2`/`canjson_v2` plus required stable
  `Idempotency-Key`; returns202 task instead of a direct body. Output is a
  single-file ZIP with the exact validated ordinary-file options. Without the
  query flag, the existing synchronous contract remains.
- `GET /api/conversations/{id}/exports/by-request/{key}`: owner-scoped no-store
  `{task: BackgroundTaskRead | null}`; does not queue, retry or extend expiry.
  A null receipt is not proof that an earlier in-flight request failed.
- Same-key conversation exports compare original options and reuse terminal
  as well as active receipts. Different intent returns409. Native artifact
  delivery/regeneration/lease endpoints are unchanged; no migration.
