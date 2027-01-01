# 后端与 API

<a id="merge-and-copy"></a>
## 开发版合并引用、清理与 Markdown 复制

合并由原调用方锁定消息并统一提交。`editing/merge_references.py` 在该事务中迁移批注、阅读位置、来源、追加记录、最近记录和分享等引用。Markdown 范围计算、规则访问、清理复核和学习各有独立模块，纯文本分析不持有数据库连接或执行文件清理。

单条 Markdown 复制先核对当前消息归属及版本，在数据库中按 UTF-8 字节数挑选正文，避免为拒绝请求加载完整历史与渲染块。剪贴板最多 4 MiB，按去重后附件计至 1,000 个，生成公开图片链接另有 100 张上限。超过交互预算时保留原选择，可按单条导出。失败时不新增公开链接。这些边界只适用于复制操作。

<a id="write-receipts"></a>
## 开发版阅读、最近记录与消息写入回执

阅读位置和最近打开项在取得对话锁后按当前归属读取对话与最近记录，刷新会话中早先读到的旧值。指定项目时先检查归属，项目不存在或不可访问均返回 404，保留原次数和上下文。重复提交相同位置不增加位置版本号。阅读、最近打开和消息写入都在本次事务内取得回执数据，提交成功才返回。另一设备随后更新或删除同一条记录时，已捕获的回执仍描述本次提交。

消息编辑、勾选任务及版本操作复用同一次读取的版本、渲染块和有序引用。资产元数据随引用获取，统计按当前消息版本的不同附件去重。局部重建沿用原行锁，从锁定的对话行读取修订号组成去重键。带操作号的编辑在同一事务保存凭据。提交后组装完整响应失败时，客户端仍可查原凭据或用相同请求重试。变更意图不能重用该操作号。合并、拆分和删除撤销沿用原响应结构。

事务内的额外工作可能延长同一消息的竞争等待。验证见[双会话交错、故障及耗时](../execution/DEEP_OPTIMIZATION_2026-12-30.md#write-receipts)。

<a id="task-waits"></a>
## 开发版任务等待、取消与恢复

任务中心根据实际状态区分排队、等待资源、已保存进度、执行中、停止核对、部分完成和失败。等待资源及让出的重建任务隐藏百分比进度条，保留已处理数量和可用的上次业务进展时间。心跳不能代替业务进展。并行内存短缺会说明转为单独处理。资源复查时间表示允许再次检查的起点，不承诺立即开工。

等资源的导入按 15、30、60 秒逐步延长复查间隔，之后维持 60 秒。排队无累计超时。只有资源等待任务时，页面根据最近一次复查时间调整查询间隔，最短 1.5 秒、最长 15 秒。普通执行仍按 1.5 秒查询。排队导出可取消。停止或重试回执丢失时先读服务端状态，不重复发送未确认的写请求。

监督器的资源耗尽退避与用户任务等待分开处理。进程启动、磁盘、内存、文件描述符或连接额度不足时逐步延长重试间隔，退避计数最高 30 秒，保留配置中更长的轮询间隔。租约和未分类数据库错误采用原轮询策略。见[执行与让出](INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#worker-turns)和[事件字段](OBSERVABILITY_CONTRACT.md#worker-pressure)。

## 导航／搜索／导入增量候选 — 2026-11-17

0062接续0061；新增范围顺序版本、项目排序覆盖、对话聚合搜索及来源绑定预览。
批次停止／放弃沿用现有任务与清理状态，不把204当完成。接口和并发边界统一见
[体验合同](NAVIGATION_SEARCH_IMPORT_EXPERIENCE.md)。仅本地候选，生产未迁移。

现役状态同步：2026-11-04；运行态以 [Project State](../../PROJECT_STATE.md)
和[当前发布回执](../execution/SMALL_ZIP_MEMORY_RELEASE_2026-11-04.md)为准。
下方带日期的 local/源码检查点保留其原验证含义，不是当前未发布清单。

## Cold merge policy resolution — source 2026-11-16

Merge admission resolves the actual `feature_policies.effective_limits` inside
`queue_conversation_merge`, immediately before its existing limit calculation.
The module's lazy `__getattr__` preserves external compatibility exports but
cannot resolve function-global names. Passive standard-worker loading remains
policy-free; no eager import, proxy policy or new API/schema is introduced.
Owned receipt replay/conflict still precedes source/policy validation. New
admission still counts nondeleted canonical messages and snapshots the real
owned limit; an unrelated owner's override cannot raise it.

Eight fresh-interpreter controls cover cold admission, replay ordering and both
standard worker roles. Scoped Linux/API/browser passes do not replace full
exact CI or production acceptance. The [single ledger](SMALL_HOST_IMPROVEMENT_STATUS.md)
owns the formal failure, retained evidence and pending release.

## Worker registration and single-use preparation — source 2026-11-15

The ordinary `python -m app.workers.import_worker` launcher prepares one
independent execution interpreter before publishing its initial idle state.
While unassigned, that child has no database connection or execution lease
and receives no user source, parser contents or File object. It accepts one
bounded kind/UUID/token byte message after genuine readiness; the original
claim, execution lease, monitor, business handler and reconciliation remain.
Every task still gets a fresh process, not a pool or reused parser.

Preparation belongs to the healthy supervision/idle-execution lease boundary.
Maintenance, recovery and pending reconciliation retire it before spawning
another child; lease loss, database errors, supersession and shutdown also
retire it. Failed readiness keeps the configured backoff without claiming,
publishing a false initial idle or falling back to a second cold executor.
Uncertain pipe delivery reconciles the claimed token and never launches a
substitute executor. The5-second ready protocol and existing stop/helper waits
remain; Windows writes readiness as bytes rather than translating LF to CRLF.
Legacy programmatic callers without the standard launcher retain their old path.

`app.models._loading` declares complete FK/relationship registration closures:

| Entry/operation | Eager modules | Mapped classes |
| --- | ---: | ---: |
| Default/API/Alembic or unrecognized main module | 40 | 92 |
| Standard supervisor | 19 | 36 |
| Execution common path | 25 | 45 |
| Selected maintenance | 29 | 55 |

Only the actual `__main__.__spec__.name` selects a worker closure; no CI/env
switch changes registration. Non-adaptive jobs, non-pure-ZIP canonical imports,
recovery and reconciliation upgrade to complete registration before business
work. Accessing a previously exported unloaded package class also upgrades;
the original90 genuine exports/75-item `__all__`, model definitions and
migrations remain. Changes to relationships require updating and testing these
closures, not deleting metadata or changing mapper events.

Upload annotations/API response classes, unselected legacy parsers, archive
record projection, noise-scan policies and Share password helpers load at their
selected operation. Compatibility exports retain the real objects. Dedicated
validated ZIP analysis avoids only the ordinary match result it would overwrite;
it retains actual document reads, admission and repair-profile matching.
Idle preparation has a real memory cost; see the
[ZIP resource boundary](ADAPTIVE_IMPORT_ARCHIVE_CONTRACT.md#single-use-worker-preparation--source-2026-11-15)
and [single status ledger](SMALL_HOST_IMPROVEMENT_STATUS.md). This source candidate
is not a production deployment or accepted exact-CI resource result.
The real-ZIP test's narrowly scoped Linux library-cache query is only a test IO
boundary; the production scanner, cold MIME detection and passive-import guards
are unchanged. See [test controls](../testing.md#worker-preparation-and-resource-failure-controls--local-2026-11-15)
for the preserved failures and separate scoped passes.

## 两轮 Web 功能合同 — 2026-10-30（已发布）

新增接口与限制见 [API 参考](../api-reference.md#累计功能补齐--2026-10-30已发布生产-head-0058)：
配置条目依附现有 subject preferences、严格类型值与 CAS revision，集合成员写锁防止
不同随机 entry ID 重复加入待读及并发越过容量。私人批注收件箱、文件目录和精确
重复候选均在数据库层按当前 owner 过滤，不由前端遍历对话拉取全集。
来源事件支持 `lineage_only=true` 分页，标题仍由每个相关对话的 owner 读取独立授权。

离线下载在锁定产物行后提交短租约，跨过 handler 返回到真正 ASGI 文件读取／传输
的时间窗。响应每 15 秒延长 90 秒有效期，成功／异常／取消时释放；不使用 pathsend。
提交后旧文件清理及全局回收候选排除有效租约。它保护可重放的清理竞态，不代表
已证明没有请求状态／网络 trace 的原始用户故障原因。包格式、权限和校验均不降低。
0054→0058 及回退边界见 [数据合同](DATA_AND_STORAGE.md)；不得自动 downgrade。

## Adaptive Import initial-analysis task (deployed 2026-10-19)

`POST /api/adaptive-import/sessions` performs bounded multipart staging and
commits an `adaptive_import_analysis` BackgroundJob, then returns the session
and task ID in queued/ANALYZING state. It does not run initial parsing,
format-family detection or grouping in the request. The existing single worker
owns that analysis and publishes progress/result into the generic task record;
Task Center reads it through `/api/tasks/active` and `/api/tasks/{job_id}`.
Owned session reads expose analysis phase/progress, and task retry reuses the
same job identity. Cancellation while queued cleans staged inputs; cancellation
after execution starts is acknowledged at worker-safe boundaries. The canonical
commit endpoint rejects a session until its initial analysis is reviewable.

This uses the existing `BackgroundJob` schema and adds no migration. Other
adaptive replacement, reanalysis and mapping routes remain bounded synchronous
FastAPI handlers executed in the thread pool. This task first shipped in
`f3b331a`; `3fbf79d/20261022_0053` was a later historical checkpoint. The
[original release report](../execution/OOM_RELEASE_2026-10-19.md) records its
exact CI, limits and runtime evidence; `PROJECT_STATE.md` owns the current
runtime snapshot. See the
[adaptive import contract](ADAPTIVE_IMPORT_CONTRACT.md#durable-initial-analysis-task).

Task query consistency (local release verification, 2026-10-16): the bounded
active, pending-cleanup and recent-terminal windows can overlap when a worker
commits between READ COMMITTED queries. `/api/tasks/active` returns one latest
projection per task identity in the existing active/terminal order, not duplicate
rows. Ownership, retention windows, per-window limits and task mutation contracts
are unchanged. Three independent-commit race cases and the full focused task API
file passed 20/20; full PostgreSQL CI remains the release gate.

Import-result lookup (deployed 2026-10-24): task and import-status reads
filter `conversation_imported` events by the requested import ID in SQL and
select only conversation IDs. They do not load unrelated event payloads or
event ORM objects. The primary result stays first; remaining IDs are deduplicated
in event-time/ID order. When deleting that primary clears its nullable import
FK, committed batch results still resolve from surviving per-conversation
events; deleting the final conversation leaves an empty result. No deleted
conversation or event is restored. The event query joins current conversations
and excludes either deletion marker and ownership no longer matching the import.
Archived conversations remain eligible. A primary without an import event has a
bounded ID-only availability check; an unowned legacy import matches only unowned
results. Counts derive from the surviving IDs, while stored task/event history
is unchanged. Noncommitted-result fast paths are unchanged. This adds no index
or migration and does not claim constant-time lookup or continued availability
after a read if another request subsequently deletes or transfers the result.

Local offline task recovery (2026-10-08): owned task serialization projects a
nullable `OfflineDownloadTarget` from allowlisted scope/ID/attachment-mode fields.
Legacy malformed payloads and unrelated tasks yield null; no raw payload, device
known revisions or private storage metadata is returned. The existing offline
admission service rechecks source ownership and retains idempotent worker/ZIP
publication. Web uses this metadata to enter its local download pipeline, not to
treat a server retry as an imported device copy. No stored-model or migration
change. See the [offline recovery contract](PWA_OFFLINE_RESILIENCE_CONTRACT.md#task-center-recovery--2026-10-08-worktree-not-deployed).

Local source safety (2026-10-08): cleanup candidates now bind exact UTF-8 source
fingerprints via migration 0050 (parent 0049), including same-ID version replacement.
The shared version writer rejects stale current ID/hash/deletion/source under a
message lock; version selection/deletion also guard the current base. Cleanup
locks all affected messages in one conversation before publishing versions.
Preview rejects source changes during preparation. See the current
[source identity contract](CONTENT_CLEANUP_CONTRACT.md#source-identity-and-concurrent-editing-local-2026-10-08).

Local noise execution (2026-10-08): `cleanup_scan_state` binds execution reads to
the owner/type/payload-checked job. Task cancellation locks/refreshes that job;
conditional requeue and final publication roll back a chunk that loses the cancel
race. Existing stale recovery projects a terminal result without an extra scan
status migration. Partial results cannot apply; fresh admission skips failed or
cancelled cursors. See [scan execution](CONTENT_CLEANUP_CONTRACT.md#scan-execution-and-cancellation-local-2026-10-08).

Local noise dismissal (2026-10-08): `cleanup_outcomes` stores a compact owner-scoped
dismissal receipt on the existing scan job. Locked dismissal commits the receipt,
job terminal state and review removal together; repeated DELETE is safe while the
receipt exists. Fresh scan/job state blocks concurrent running work, and failed
jobs no longer remain as orphan retry rows. The read-only dismissal lookup is
separate from cleanup completion; canonical message versions stay unchanged.
No new migration. See the [cleanup contract](CONTENT_CLEANUP_CONTRACT.md#empty-results-and-dismissal-local-2026-10-08).

Local rescan recovery (2026-10-07): `cleanup_scan_requests` shares durable job
admission between global scans and original-scan-scoped retries. `cleanup_outcomes`
preserves admission identity before setting completion identity. Migration 0049
indexes this owner/type/JSON lookup; no content migration. The new read-only
rescan receipt endpoint and additive previous-scan metadata are described in the
[cleanup contract](CONTENT_CLEANUP_CONTRACT.md#rescan-recovery-local-2026-10-07).

Local cleanup differences (2026-10-07): preview returns additive code-point
removal ranges from validated selected occurrences, suppressing them on conflict.
Retained text is joined once instead of copied for each removal. Token validation,
ownership, pagination and Apply remain unchanged; see
[cleanup presentation](CONTENT_CLEANUP_CONTRACT.md#candidate-and-result-presentation).

Local noise navigation (2026-10-07): scan groups support literal, bounded title
search before paging. Import-filtered pending reads authorize the import and bind
the latest existing job; rescan retains its parent-import relationship. Empty
pending results never assert a clean source. See
[cleanup navigation](CONTENT_CLEANUP_CONTRACT.md#import-entry-and-review-navigation).

Local registration recovery (2026-10-07): Root registration PUT supports optional
mode/base revision, fresh locked policy comparison and changed-field audit metadata.
No-op/check reads do not add success audits. First creation retains deployment defaults;
the same transaction commits policy/audit and snapshots the acknowledged response.
See [registration policy recovery](AUTHENTICATION_CONTRACT.md#registration-policy-recovery-local-2026-10-07).

Local feature-policy recovery (2026-10-07): Root policy reads/writes expose a
content-derived revision. Optional base comparisons run after PostgreSQL
serialization and a fresh row lock, including singleton creation. Stale requests
return `FEATURE_POLICY_CHANGED`; partial legacy requests remain compatible.
The response is captured before commit and only delivered after commit succeeds.
No schema change. See the [administration contract](ADMINISTRATION_CONTRACT.md#feature-policy-recovery-local-2026-10-07).

Local cleanup completion (2026-10-07): owner-scoped outcome reads and POST replay
reuse the original BackgroundJob. The final conversation and completion receipt
commit atomically; earlier conversation checkpoints remain resumable. No schema
change. See [completion contract](CONTENT_CLEANUP_CONTRACT.md#completion-recovery-local-2026-10-07)
for cumulative/per-attempt counts, ownership and terminal task visibility.

Local noise-review recovery (2026-10-07): filtered bulk decision writes add a
committed `scan` count snapshot without changing existing fields or authorization.
Single decision writes retain their scan-shaped response. See
[Content Cleanup Contract](CONTENT_CLEANUP_CONTRACT.md#review-recovery-local-2026-10-07)
for transaction acknowledgement and preview/read recovery. Completion extends the
final apply transaction as described above.

Local account recovery (2026-10-07): status and approval/rejection writes return
an additive full `user` snapshot after commit, preserving old `id`/`status` fields.
The snapshot uses the existing directory serializer within the transaction;
authorization and account/session transitions remain unchanged. Details:
[Administration Contract](ADMINISTRATION_CONTRACT.md#account-action-recovery-local-2026-10-07).

Share settings updates support an optional opaque base revision, checked after
owner filtering and a fresh row-locked read. Visitor access counters do not change
this revision. Stale updates return `SHARE_SETTINGS_CHANGED`; old partial PATCH
clients remain compatible. Owner-only latest settings reads and details are
defined in [API reference](../api-reference.md#shares). No schema migration or
public Share URL change is involved (local work, 2026-10-07).

Administrator invitation/audit pagination and durable account-deletion cleanup
reuse the current models, task worker and API boundary. Authenticated personal
subject-key writes acquire a shared account row lock after their existing
resource advisory locks; deletion retains preference-lock ordering. This prevents
late request resurrection without serializing all Reader reads. Public task
results contain cleanup counts, never file storage keys. Current details:
[Administration Contract](ADMINISTRATION_CONTRACT.md).

2026-10-02 current archive update: system exports now use `.cr v5` with
credential-free account identities; v4 restores require explicit ownership
mapping when authenticated. Bounded export snapshots, validation and rollback
are defined in [Data Archive Contract](DATA_ARCHIVE_CONTRACT.md), which
supersedes the older v4 export description below. Personal backup and restore
use `/api/me/archive/*`, the existing worker, complete preflight and the
account/digest receipt migration `20261001_0041`. The personal settings/Task
Center flow has API/PostgreSQL/browser coverage. System restore now uses `/api/system/archive/*`, persisted revision-checked
account choices (`20261002_0042`) and the existing worker. Root-only admission,
global restore locking, a second empty-instance check and atomic receipts guard
retries/concurrency. The old synchronous route remains compatible. V5 configuration schema 1 now covers
format/rule grants and publication, account preferences, existing Skills and
feature/access policy. Export runs full preflight and restore-capacity checks
before publication. Earlier v4/v5 reading is preserved. The “not deployed”
statement describes this 2026-10-02 checkpoint, not the current release state.

## Account and ownership contract (introduced 2026-09-01)

`AuthenticationMiddleware` protects private API routes and derives an
`OwnershipScope` from the server session. CRUD, imports, jobs, projects,
messages, attachments, annotations, search, TOC, exports, Offline packages,
Skills and cleanup scans reject cross-account IDs as not found. Admin access
routes manage registration mode, invitations, user status and reset grants;
system archive routes are `ADMIN`-only when authentication is enabled. Share
routes keep independent token authorization.

Migration `20260927_0033` was the repository and production head at that
checkpoint. Later schema state is maintained in `PROJECT_STATE.md` and the
accepted release record. Older statements below that say there is no auth
middleware or application rate limit are superseded historical text.

## JSON + Markdown pairing v5 (current)

`POST /api/imports/preview` reads the multipart batch before final source classification. A compatible exporter JSON supplies the expected non-empty message identities to Markdown detection, so Prompt-only and Response-only exporter Markdown can be paired without making arbitrary Markdown importable by itself.

The pairing contract is:

1. JSON owns metadata, role, timestamp, source index and order.
2. Empty messages on either side are ignored at any position and counted separately.
3. When every non-empty JSON message has one unique, ordered role/timestamp
   identity in Markdown, pairing is linear. Additional untimed
   `Prompt`/`Response` headings remain part of message content and do not enter
   similarity matching.
4. Timed extras, duplicate identities and other ambiguous inputs use the
   existing bounded monotonic message-level alignment; exact and normalized
   text are strongest, and unique role/timestamp plus recognizable rich
   Markdown supports historical lossy-JSON exports.
5. Missing head/middle/tail messages, competing optimal paths and unrelated plain bodies produce explicit alignment issues and block commit. Source artifacts stay intact.
6. Valid paired Markdown owns canonical display Markdown; canonical JSON remains the identity/provenance authority.

Parser identities are `chat-reader-import-v6` and `markdown-parser-v5`.
Exporter JSON `messages[].say` must be a string: objects, arrays, numbers and
booleans are rejected instead of becoming Python representations. Missing/null
values keep legacy empty-message handling, with an explicit per-message warning.
String source bytes/text are not normalized for persistence by this validation.
This does not reopen the rejected official-graph format or alter v5 pairing.
Alignment diagnostics include `source`, zero-based `source_index`, `role`, optional `timestamp` and `reason`. Bounded pairing errors remain structured HTTP 422 responses (`pairing_candidate_limit`, `pairing_complexity_limit`, `pairing_timeout`, `pairing_ambiguous`, `alignment_failed`).

Adaptive mapping's canonical preview returns at most 12 messages and the first
2,000 characters per message, plus full `message_count` and per-message
`content_truncated`. The UI explicitly labels both bounds and offers read-only
Rendered/Source views through the shared renderer. Switching views does not save
a mapping or issue another preview request. These are sample bounds, not
canonical import truncation; save/commit continues using full message content.

Preview accepts no more than two multipart files: one JSON and one Markdown.
`MAX_IMPORT_FILE_SIZE_MB` defaults to 500 MiB per import file and is checked before the
pair is parsed. The Adaptive Import session retains its separate 512 MiB
aggregate bound, so a batch is still bounded even when one file is large.

Requests containing a file over `UPLOAD_HEAVY_THRESHOLD_MB` enter the bounded
analysis admission queue. The queue has one active analysis slot by default.
Admission requires the configured fixed memory reserve plus
`UPLOAD_ANALYSIS_MEMORY_FACTOR` (default 32) times the aggregate input bytes.
The default exceeds a synthetic dense-JSON `analyze_json` allocation ratio of
25.01×, but remains a working-set estimate, not a hard parser memory limit.
Because multipart parsing runs before the endpoint, `MULTIPART_SPOOL_MAX_SIZE_KB`
(default 64 KiB) limits how much each uploaded file may remain in the
in-memory spool; larger parts spill to the task temporary directory. This is
separate from parser analysis admission and does not change the persisted
per-file or batch size limits.
On Linux, available headroom is the lower of host `MemAvailable` and visible
cgroup-v1/v2 headroom, including tighter parent limits; an unavailable memory
probe fails closed for heavy analysis. Insufficient memory returns a structured
retryable 429 immediately rather than holding a request thread while waiting
for headroom. Attachment staging uses the same
per-file limit and an independent nonblocking heavy-upload slot; its bounded
disk copy does not require the import parser's memory reserve. Production Nginx
streams the three exact large-upload paths directly to the loopback-bound API,
avoiding Next.js's 10 MiB request clone. Adaptive sessions keep their 512 MiB
aggregate limit.

**Body-retention bounds (released in 50f6de4, 2026-10-19):** canonical draft
commit now measures/admission-checks one conversation before allocating its
JSON record, including small records; draft writing is incremental with
unchanged bytes. Search rebuild bounds body fetches and pending text rather
than relying solely on a 500-record batch. Direct legacy Markdown now streams
into the existing prepared-download spool; Markdown/CanJSON body batches and
Offline message/search body batches are eight. Offline uses keyset message reads and streams
annotation/attachment arrays without changing package/Dexie versions.
Legacy conversation `.cr` export streams historical versions with SQL ID
subqueries; import uses byte-aware batches and bounded record/document reads,
and applies the existing compressed/expanded/object/JSON size settings.
Oversized JSON records fail explicitly; failed ZIP writes clean private staging.
These bounds do not eliminate single-record, metadata or cross-process resource
costs. See the
[original local repair and verification limits](../execution/OOM_IMPORT_EXPORT_FOLLOWUP_2026-10-19.md).

The [local continuation](../execution/OOM_SEARCH_GZIP_FOLLOWUP_2026-10-19.md)
projects only required attachment-index fields, streams eight rows and joins
the newest ready extract without loading metadata/captions or per-occurrence
application queries. Annotation bodies use eight-row windows; stale search
cleanup uses 200-ID keyset pages with identity synchronization and rollback,
not a second read of every quote/comment body. The per-conversation seen-ID
set and single-record costs remain.
Gzip detection/parsing reads at most 64 KiB and rechecks expanding input
headroom before large JSON decoding. Resource errors propagate as retryable
429/task failure rather than format drift. Native CanJSON no longer fails on
missing generic selectors. This continuation also ships in 50f6de4 with no new
route or migration; its local allocation results are not production load acceptance.

Selecting or deleting a message version commits the canonical message and
returns `derived_status` (`ready` or `queued`) plus an optional
`derived_job_id`. Search and TOC rebuilds run through the existing idempotent
BackgroundJob path after the canonical transaction commits.

The rebuild takes `FOR KEY SHARE` on the live conversation before changing
child rows. A batched worker reacquires this lock after each commit and
progress callback, including before it publishes search and TOC rows. Deletion
can record its tombstone during a batch. Its `FOR UPDATE` cleanup waits for
that batch to release the parent, and a new batch stops at the tombstone.

## Conversation merge execution (current)

- The November 25 source candidate recognizes actual HTML `href/src/poster` resource attributes inside imported Markdown/paragraph text as well as Markdown destinations. Copying and source-edit occurrence generation use source coordinates and canonical block context; literal code, comments, escaped markup and link-title text are not bindings. This fixes valid imported HTML cards being rejected before copying; it is not a production data migration or permission to repair source rows automatically. [Incident and verification boundary](../evidence/merge-html-2026-11-25/README.md).
- Merge is an atomic background job that creates an independent target conversation. It copies all active source messages, every `MessageVersion`, every canonical `RenderBlock`, source refs, and non-deleted annotations (including conflict copies) through bounded bulk batches. ID maps preserve `based_on_version_id`, current-version pointers, block indexes, quotes, offsets, and context anchors.
- Conversation Merge prepares attachment recovery in bounded version batches, with an independent identity map for each source Conversation. Active owned attachments retain their availability and scan policy. Missing, deleted or out-of-scope references receive a target-owned missing placeholder, without borrowing bytes or metadata even from another selected source. Real canonical references can recover absent occurrences; an invalid location is repaired only when exactly one real block proves it, otherwise retained as unlocated. Source rows remain unchanged, and final target ownership/reference checks remain mandatory. Source editing, splitting and synchronous adjacent Message Merge retain strict source validation, returning `422 attachment_integrity_invalid` for invalid source graphs without changing the original.
- Committed merge receipts and lineage events expose `attachment_recovery` counts (`missing_attachments`, `repaired_occurrences`, `unlocated_occurrences`). Missing/unlocated results display “merged, attachments need review”, not an undifferentiated failure or full-resource success. Body/original preservation and the existing open-result action remain visible; a committed result never invites a duplicate retry. The existing import missing-resource contract is unchanged.
- Attachment ID remapping is applied consistently to MessageVersion display/plain/hash and block JSON plus RenderBlock plain text, structured data and sanitized HTML. Because the rewritten UUID changes canonical content, the current rewritten version hash is batch-synchronized to its target Message row; source hashes are never retained as the target authority.
- The merge path does not rebuild canonical Markdown render blocks or headings. Reference parsing retains whole-source syntax and ordered block coordinates, including literals split across paragraphs. TOC rows are remapped from source headings; search uses lightweight projections and refreshes PostgreSQL `search_tsv` once after annotation indexing.
- Statistics, content hash, `offline_revision`, project link, source events, and global heading slugs publish in the same transaction. Cancellation checks run at each batch and before publication, so no partial target conversation remains.
- Final target attachment validation loads versions, occurrences and RenderBlocks in bounded version batches. It never expands the complete RenderBlock ID map into one PostgreSQL `IN` query; this preserves the fail-closed graph check without approaching the 65,535 bind-parameter protocol ceiling.
- Merge admission counts canonical non-deleted Message rows before queueing. `InstanceFeaturePolicy.maximum_merge_message_count` defaults to 1,000 and is root-admin configurable from 2 to 100,000; oversized requests return HTTP 422 before consuming worker time. The policy is a capacity boundary and does not weaken the batched correctness checks.

### Background task cancellation

| Endpoint/state | Contract |
| --- | --- |
| `POST /api/tasks/{job_id}/cancel` | Merge or ordered conversation deletion; queued jobs become `cancelled`, processing jobs become `cancelling`; repeats are idempotent. |
| `cancelling` | Merge finishes its current call and rolls back before publish; deletion finishes the current conversation commit, then records `cancelled` before starting another item. |
| stale recovery | At most three automatic attempts; exhausted jobs become `failed`. Explicit retry resets `attempt_count`. |

`BackgroundTaskRead` includes `cancellable` and `attempt_count`. Production Compose limits the worker to `${IMPORT_WORKER_MEMORY_LIMIT:-640m}`.

Bulk and row-level permanent conversation deletion use
`POST /api/conversations/batch-delete` and the `conversation_batch_delete`
background job. IDs are processed in the visible top-to-bottom order, one
conversation per worker turn, and each conversation commits independently.
The job yields and requeues after every completed item so imports and other
interactive work remain responsive. Progress includes the IDs already deleted
so lists can remove completed rows without waiting for the whole batch.
Cancellation finishes the current deletion and prevents the next one; failed
items remain available and are reported in the task result. The existing
single-conversation DELETE route remains a synchronous compatibility endpoint
for API clients, while the Web UI uses the queued path.

### Artifact publication and import recovery

Offline packages and asynchronous export archives use the shared artifact lifecycle: same-volume server-owned staging file, ZIP validation, atomic publication to the job-owned final path, database flush, worker-owned outer commit, then best-effort cleanup of superseded Offline files. A download endpoint only exposes a job in `committed` state whose DB row resolves inside the controlled storage root to a final file of the declared size. A failed commit may leave an unreferenced final file for future dry-run cleanup, but never removes the previously committed Offline artifact.

ImportRecord stale recovery shares `MAX_AUTOMATIC_ATTEMPTS = 3` with BackgroundJob. A terminal ImportRecord remains failed until explicit `POST /api/tasks/{import_id}/retry`; that action starts a fresh bounded lifecycle and cannot be requeued indefinitely by the stale scanner. See [Artifact Lifecycle Contract](ARTIFACT_LIFECYCLE_CONTRACT.md) for the crash matrix and dry-run-only cleanup taxonomy.

The ten-fixture isolated regression baseline contains 398 effective messages and 51,866 canonical render blocks. It merged in 7.26 seconds with 132.9 MiB peak process RSS; the paired import reported 13 trailing-empty messages and no blocking alignment ambiguity.

最后核验：2026-08-04

## 技术边界

- Python 3.11+、FastAPI、SQLAlchemy 2、Alembic、Pydantic Settings、psycopg 3。
- 入口：`apps/api/app/main.py`；API metadata version `0.12.0`。
- 当前本地 OpenAPI 为 99 paths / 117 operations；附件 GET/HEAD 使用独立 operation ID。
- route 位于 `apps/api/app/api/routes/`；业务逻辑位于 `services/`；持久化实体位于 `models/`；传输 schema 位于 `schemas/`。
- 没有 auth middleware、Redis、SSE/WebSocket、AI provider client、应用级限流或计费中间件。

完整端点表见 [API 参考](../api-reference.md)，本页不重复维护每个 Method/Path。

## 资源边界

### Runtime data-boundary map (2026-09-01)

The following boundaries are product contracts, not interchangeable storage
views. A surface may call a shared resolver only within its own authorization
scope and representation contract.

| Surface / pipeline | Owns and may read | Must not read or publish |
| --- | --- | --- |
| Owner Reader | Canonical Conversation, current MessageVersion/RenderBlock, Reader position, owner attachment occurrences | Share tokens, Offline-only cache records, user Skill contents, `.cr` archive internals |
| Public Share | Token-scoped conversation projection, permitted attachments and read-only TOC/search | Owner mutations, account/settings/Skills, unrelated conversations, private task payloads |
| Offline Reader | Browser-imported package snapshot, local annotations, cached attachment bytes and local reading position | Server-only backup/security/import-profile APIs, owner Skill management, live worker/task state |
| Skills | Three pinned default Bundles and authorized personal/system immutable Bundle revisions; legacy text reads | Conversation正文, private objects in public Share, execution of uploaded code, external model uploads |
| `.cr` restore | Archive manifest, archive payload and canonical restore transaction | Adaptive JSON/Markdown mapping, active Archived lifecycle state, permanent conversion history |

Allowed crossings are explicit: Owner Reader may produce an Offline package or
a Share projection through their existing export boundaries; Offline and Share
may reuse locator semantics only after applying their own permission and data
scope. No pipeline may promote a derived projection to canonical data merely
because it is readable there. Changes to one boundary must preserve the others
and must be tested at the corresponding API/UI level.

| 资源组 | 责任 |
| --- | --- |
| imports/tasks | Adaptive JSON/Markdown session/group/family/profile、独立 `.cr`、ImportDraft、commit、warnings、durable job、retry/stale recovery |
| conversations/messages | canonical 管理、完整轮次、索引、拆分/合并、版本 |
| projects/reading/preferences | 单 Project 归属、排序、位置、最近、阅读偏好 |
| search/toc | PostgreSQL full-text + trigram、SearchDocument、Heading |
| annotations/notebook | CRUD、锚点 revision、离线同步、冲突副本 |
| shares/shared | 创建/撤销与 token-scoped 只读数据，附件范围同步校验 |
| attachments | Bundle preview/commit、AssetStore、扫描、Range content、Share content、派生对象和生命周期 |
| exports/offline | Markdown v2/CanJSON v2 流、`.cr` artifact、Context Package、catalog 和增量 v3 package |

## 关键数据流

### Adaptive Import

```text
JSON/Markdown SourceFile[] (candidate also accepts validated ZIP sources)
-> Analyzer -> InputGroup[] -> StructureFamily[]
-> Built-in/Learned ImportProfileRevision or Mapping
-> CanonicalConversationDraft[] -> full-family validation
-> imports + source artifact + ImportDraft
-> explicit commit -> background_jobs -> worker reads the same Draft
-> conversation/messages/versions/blocks/headings/search -> publish

.cr -> independent archive preview/restore
```

Session、Group、Family、Profile/Revision 与 Mapping/validation 合同见 [Adaptive Import Contract](ADAPTIVE_IMPORT_CONTRACT.md)。CanJSON v1/v2、Chat Reader Native 与 Prompt/Response Markdown 通过 Built-in Profile 使用同一上层 resolution contract。Learned Profile 仅保存无正文 signature、selector、role 字典、relation、noise 与受控 transform。

Source candidate (2026-11-03) additionally accepts the bounded conversation
export ZIP and generic Markdown ZIP shapes. ZIP member preview/classification,
local-resource identity, attachment storage and rollback are specified in the
[Adaptive Import ZIP Contract](ADAPTIVE_IMPORT_ARCHIVE_CONTRACT.md). It reuses
the canonical attachment pipeline, adds no migration, and is not evidence of a
deployed API until the user completes CI and release checks.
The completion review adds monotonic replacement classification versions,
real-block occurrence binding, code-example/path protection, and recoverable
catalog/canonical-draft snapshots. Editable-session locking excludes progress
polling and preserves job-first analysis cancellation; post-commit response
failure does not delete committed source bytes. See the
[review receipt](../execution/ux-audit-reader-zip-completion-2026-11-03.md).

来源解析错误保持在 `InputGroup/INVALID Family`，不会阻塞同 session 中其他 Family 的 Mapping。未提交 session 可通过 reanalyze、artifact replacement、Group exclusion 或 regrouping 恢复；恢复操作重建 Family/ImportPlan，最终 commit 仍要求所有保留 Group 都处于可验证的 EXACT/COMPATIBLE 路径。替换与排除遵循数据库提交后再清理旧临时源文件的边界。

形式 1 会分别删除 JSON/Markdown 尾部的空白消息，再按非空消息顺序校验 role 与 timestamp。配对解析枚举全部 `Prompt`/`Response` 标题候选，以 JSON 的角色、规范化时间和顺序建立完整单调路径，再按正文相似度和长度偏差选择唯一最佳路径；未选候选作为 Markdown 正文保留。只有完整路径唯一时启用辅助分段，同分、缺失或顺序冲突仍产生 conflict 并阻止 commit。消息状态为 exact、normalized 或 by_order 时，canonical `display_markdown` 取 Markdown；JSON-only 仍取 JSON。Markdown-only 与无可靠时间序列继续使用保守兼容解析，未闭合围栏恢复保持不变。parser/Markdown parser 当前为 v4，`ChatGPT Exporter (https://www.chatgptexporter.com)` 是受支持的 `powered_by` 值。

### 阅读与定位

```text
anchor message -> reader_turns groups full user-led turn
-> batch current versions + all blocks -> ReaderTurnResponse
-> client atomic mount/stabilize/align -> save reading position
```

message-window 和 block-range 端点仍保留兼容性与其他功能，但不是主 Reader 正文加载路径。

### 搜索与编辑

搜索包含 canonical conversation/message/heading/code/annotation/attachment，
不把导入 raw artifact 当作正文。SQL substring 的 `\`、`%`、`_` 按字面转义；
这些符号查询不通过全文分支扩大为 token 候选，普通文本保留既有全文排名。
全局和仅按项目限定的查询继续折叠同 hash 的 message，`occurrence_count` 表示
出现的会话数。明确传入 `conversation_id` 时保留不同消息的独立结果与落点；
相同消息内的多个命中仍在 `matches` 中，计数不改成命中数。

`SearchMatch` 仅指向 canonical `RenderBlock.plain_text` 的 Unicode code point
左闭右开范围；规范化搜索影子保留到原文的映射，quote 等于原文切片。
搜索响应带 `offset`、`total`、`has_more`；当前对话和离线 Reader 按页追加结果，
不扩大正文或单文档匹配预算。单个正文文档最多返回 100 个 `matches`，超过时
`matches_truncated=true`，而不是把前 100 个伪装成完整命中集合。
heading/code 限定所属 block，每个结果最多构造 100 个命中，配额在内部循环中生效。
这不是数据库候选分页或总内存优化，也不承诺新增完整 Unicode casefold 召回。

全局/侧栏使用同一链接构造器；正文链接携带 message/version/block 与范围终点，
不携带 quote/context。Reader 从已授权的当前块还原摘录并校验身份、范围及已知 quote，
精确范围优先于重复摘录重匹配；旧版本、缺失块或非法范围退到消息，不制造精确高亮。
既有不带范围终点的链接继续兼容。附件结果通过可选 `attachment_id`/
`attachment_display_name` 打开现有文件面板并定位文件行，不自动预览或下载；
附件提取文本不是正文偏移。批注结果打开批注并沿用其保存锚点，不将评论命中当正文范围。
离线复用现有 FlexSearch 与 canonical blocks：conversation/type/role 在回传分页与
lookahead 之前共同筛选。2026-10-28 CI 修复撤回复合标签路径：安装版本在标签
相交前隐式截断至 100 个内容候选。作用域查询现在显式以索引文档总数为正上限，
再按既有文档映射筛选／去重，最后截取有界回传页与非精确总数；不是固定倍数过取。
当前对话只查询内容域，不能因会话标题或内部类型命中而冒充正文；全库仍可搜标题。
附件自己的文件名属于文件内容域，旧记录只有提取正文时也保留名称检索；批注搜索
引用／评论，但定位使用保存锚点。不创建逐对话全文索引或额外范围标签成员表。
这是作用域正确性修复，不承诺词法／排名完全一致，也不是总内存或分页性能优化。

离线当前对话与 `/library` 侧栏共用目标投影和链接构造器，始终留在
`/library?conversationId=…`；正文传当前可验证的 canonical 范围，文件／批注进入
既有面板。query、结果集、路由或组件卸载会退休待完成的侧栏选择；失败保留结果并
允许重试。旧包缺 blocks 时保留消息级结果，不从摘要伪造范围；版本字段可选 nullable，
优先保留索引身份，缺字段才回退本机当前版本。离线包 v1/v2/v3、Dexie v2 和
已有本机数据无需迁移。
本轮发布/验证状态以 `PROJECT_STATE.md` 和
[首批记录](../execution/SEARCH_CORRECTNESS_2026-10-27.md)、
[检索完整性跟进](../execution/SEARCH_RECALL_OFFLINE_2026-10-27.md)为准。

编辑默认生成新 MessageVersion；第一版永久不可覆盖或删除，第二版及以后可通过显式 `replace_current` 原地覆盖。版本选择只更新单消息 `current_version_id`，版本删除在需要时先回退当前版本，并重定位或标记批注。上述写操作会更新 message/conversation 派生字段、offline revision、blocks、headings 和 SearchDocument，并写审计事件。MessageVersion 记录 normalizer、Markdown parser、block builder 和 search document 版本；幂等 derived rebuild 任务可升级历史派生数据和旧 hash。

<a id="history-copy"></a>
### 开发版编辑、合并和拆分

编辑、恢复版本、新建或替换消息、相邻消息合并及单消息拆分将变化的消息 ID 交给局部索引。空白编辑直接拒绝。异步统计保留原对话摘要算法，按顺序流式读取当前正文。PostgreSQL 发布前通过 `FOR NO KEY UPDATE` 核对离线修订。若有编辑已经提交，在锁内重新读取一次，避免旧统计覆盖新内容。派生刷新本身不增加离线修订。见[并发与中断补验](../execution/DEEP_OPTIMIZATION_2026-12-30.md#history-races)。

`range_copy` 复制包含起止消息的连续区间，`boundary_copy` 在指定消息之后拆成两份，`discrete_copy` 按原顺序复制点选消息。原连续区间接口仍可用。三种模式都校验空结果、重复 ID、跨对话 ID、非法边界和目标项目。Reader 每页取 100 条摘要，按序号或消息锚点获取页外端点。`dialogue-index` 和预览返回 `source_revision`，新客户端提交时带回该值。来源发生变化时返回 409，须重新选择。

合并和拆分以临时 SQLite 文件记录消息头和各类标识映射，按页写入同一个 PostgreSQL 事务，结束后释放临时文件。保留所选消息的历史版本、当前版本、渲染块、来源和附件引用。拆分只复制选区、历史及其批注实际使用的附件关联。原先没有块定位的版本级关联保留空位置，错误块、失效或跨对话引用仍拒绝。合并可在新副本中修复缺失关联。复制所属账户的批注、冲突关系及最近一次仍落在选区内的阅读位置，改写定位字段，保留原文中的普通标识。最后再次校验来源和目标项目。原对话内容及原阅读位置不变。

`POST /api/conversations/{id}/split-workspace/requests` 要求 1–128 字符 `Idempotency-Key`。带 `Prefer: respond-async` 时，所选消息、历史版本、附件出现记录或块任一超过 200，或历史 Markdown 合计超过 512 KiB，返回 202 及 `conversation_split` 任务。其余按原同步路径返回 200。这些值仅决定执行位置。没有该偏好头的旧客户端仍可同步处理。旧 `/split-workspace` 无键调用没有幂等保证。

受理和发布分别按来源与 key 取得事务锁。授权复核后优先返回已提交回执，其次返回已有任务，同键不同请求返回 409。任务中心按任务 ID 查询进度，只有提交成功才能打开结果。边界拆分的两份副本、回执和任务成功状态共同提交。取消或失败不留下半份副本。硬删除来源会级联删除回执。沿用 `20261029_0054` 的回执表，当前 head 为 `20261219_0074`。见[实测与限制](../execution/DEEP_OPTIMIZATION_2026-12-30.md#history-local)及[部署记录](../deployment.md)。

### Share

```text
create -> random token returned once -> DB stores hash/prefix
-> /api/shared/{token}/* validates expiry/revoke/scope/options
-> read-only reader-turn/index/toc/private includes/export permission
```

### 离线

```text
 catalog + known_revisions + asset_mode -> offline_package job
-> v3 ZIP contains only new/changed conversations and optional attachment objects
-> browser verifies/imports transactionally
-> local annotation/notebook outbox -> sync receipt/conflict copy
```

### Attachments and Context Package

`.crbundle` is no longer a product import format. Ordinary attachment upload,
conversation-scoped Attachment/AssetObject identity, Reader/Share/Offline
rendering and `.cr` archive restoration remain unchanged. Adaptive Import does
not make private artifact endpoints public and does not persist source content
inside an Import Profile.

Ordinary uploads use expiring `attachment_upload_sessions/items`. The conversation attachment endpoint explicitly finalizes an uploaded item, promotes/reuses AssetObject bytes, and creates a conversation-owned Attachment identity. Message save never promotes uploads: it only references Attachments that already belong to the conversation. Split/merge clone Attachment identities for the target conversation, reuse AssetObject bytes, and rewrite occurrence/block/source Markdown IDs.

`PATCH /api/conversations/{conversation_id}/attachments/{attachment_id}` treats a
display-name change as a derived-state mutation: affected conversation search
documents are rebuilt and each affected conversation's `offline_revision` is
bumped before the same transaction commits. The owning conversation is included
even when the attachment has no message reference. A derived-write failure
rolls back name, search and revision together. An unchanged normalized name is
a no-op; original filenames remain part of the existing search text. Existing
conversation/attachment ownership and availability checks are unchanged.

The source editor may use a transient upload marker while an item is in flight, but successful upload finalization replaces it with `cr-asset://<attachment-uuid>` before save. `PATCH /api/messages/{id}` rejects non-empty legacy `upload_item_ids`, unresolved upload markers, mismatched Markdown/occurrence declarations, duplicate occurrence keys, and cross-conversation Attachment IDs. Its synchronous transaction is limited to base-version validation, one batch Attachment ownership query, the current Markdown/version/render blocks/occurrences, current-version pointer and required annotation migration. Whole-conversation search, TOC, statistics and summary rebuild is queued after commit through a coalesced `conversation_derived_rebuild` task.

The edit response returns the refreshed message, MessageVersion, render blocks, AttachmentOccurrences and conversation attachment summary. It records structured timing for request parsing, base-version check, attachment validation, Markdown parsing, version/block/occurrence writes, commit and response serialization; requests over one second emit a slow-save warning.

GFM task markers carry deterministic `task_key`, checked state, source offset, label and ordinal metadata in the current paragraph RenderBlock. `POST /api/messages/{message_id}/tasks/{task_key}/toggle` requires `base_version_id`: toggling v1 creates a new version, while v2+ explicitly replaces the current version. It reuses the bounded message-edit transaction and preserves attachment occurrences. Unknown/stale keys and base-version conflicts are rejected instead of toggling a task by display order alone.

Owner and Share attachment content routes authorize before stat/read and implement the shared GET/HEAD single-byte-Range contract. Offline v3 stores attachment metadata/occurrence in Dexie v2 and policy-allowed blobs in Cache Storage while preserving `scanner_disabled`; it never relabels them clean. Bounded `text_extract`, `image_thumbnail`, and `image_preview` jobs reuse AssetDerivative/BackgroundJob. Owner text search uses signed continuation cursors; Owner batch ZIP uses the worker and ExportArtifact rather than API/browser memory. Limits and Share/Offline boundaries are frozen in [Attachment Renderer Contract](ATTACHMENT_RENDERER_CONTRACT.md).

Conversation export defaults to Context Package, independently of attachment inclusion; CanJSON/Markdown remain separate choices. Saved Current/Index are optional members of full Context exports and excluded from partial scopes. Canonical JSONL includes the old versions needed by exported annotation anchors; it is not a full application backup. Secondary projection options remain on the existing export contracts, and active attachment metadata survives binary omission. See [Context Package](CONTEXT_PACKAGE_CONTRACT.md) for online/offline projection and [Data Archive](DATA_ARCHIVE_CONTRACT.md) for current personal/system `.cr` versions, identity restoration and legacy compatibility. The app never executes Skill scripts or promotes Continuation text to canonical message truth.

The current deployment policy does not inspect attachment contents for secrets or exclude files by filename/content. Export still verifies object status, controlled path and byte size, but does not re-hash file bytes while reading. Scanner state remains explicit (`scanner_disabled` on King), so an included object is not asserted clean or safe.

## 后台任务

单 worker 处理 import、conversation merge、`.cr` export、historical auto-clean 和 offline package。任务使用 PostgreSQL queue、heartbeat、stale recovery、retry 与 idempotency key；单并发是小内存部署的当前控制，不是通用并发 job framework。

## 错误与可观察性

- 业务错误多使用 FastAPI `HTTPException(detail=...)`；validation 使用标准 422。
- 日志来自 Uvicorn、worker/Python logging 和 Docker json-file rotation。
- 仓库没有 Sentry/OpenTelemetry/APM/告警配置；生产需通过容器状态、health、failed jobs 和外部监控补足。
- 生产同源层不保证公开 OpenAPI；精确 schema 在受控环境调用 `app.openapi()`。
# 2026-08-09 Addendum: Conversation Editing And Import Pairing

## Manual message operations

`POST /api/conversations` creates a non-empty User and Assistant message pair in one transaction. `POST /api/conversations/{conversation_id}/messages/insert` inserts one message before/after an anchor or a fixed User -> Assistant pair. The existing `order_key` is used for midpoint allocation and local rebalance. The API validates `expected_offline_revision` and returns `409` for stale clients.

`DELETE /api/messages/{message_id}` marks the current message deleted without a Trash view. `POST /api/messages/{message_id}/restore` supports short undo. Both endpoints accept `expected_offline_revision`; historical versions and attachment objects remain available. Derived search/TOC/statistics work is queued after commit.

Every successful conversation mutation returns the post-commit `conversation_revision` with the canonical affected resource where applicable. Web applies that response before enabling the next mutation. Restore is idempotent after a successful cycle; a failed restore remains retryable in the UI.

## Exporter JSON + Markdown pairing

When each non-empty JSON message has one unique Markdown heading with the same role and normalized timestamp, pairing uses a direct linear candidate path. Ambiguous or over-budget fallback pairing returns structured HTTP 422 (`pairing_candidate_limit`, `pairing_complexity_limit`, `pairing_timeout`, or `pairing_ambiguous`) instead of an unhandled 500. The `CHAT_READER_E2E_FIXTURE_DIR` test setting is only used by tests.

## Browser-side complex attachment viewers

The existing attachment provider/shell remains the only viewer path. Registry capabilities now include `document`, `spreadsheet`, `presentation`, and `archive`. The corresponding lazy viewer runs in a browser Worker, uses bounded `fflate` ZIP expansion, extracts read-only text/tables/slides, and retains original download. Legacy Office/TAR/EPUB/CAD/3D types remain download-only. No new database table, migration, ClamAV process, or King-side conversion service is required.
### Reader locator resolver (2026-09-01 local foundation)

Remote owner navigation may resolve a target through
`POST /api/conversations/{conversation_id}/resolve-locator`. The response is a
content-free `ResolvedLocator` with message/version/block identity and
canonical offsets. Attachment targets must include `attachment_id` and
`occurrence_key`; missing or ambiguous occurrences fail closed. Historical
version anchors are remapped to the current Reader version rather than being
looked up through rendered DOM text. Share uses a token-scoped variant after
validating the share message scope; Offline resolves the same DTO against its
local Dexie snapshot and never calls the owner endpoint.

### Account preference versions (2026-10-01 working tree)

`UserPreference` owns per-field server revisions plus default focus and
annotation position. Migration `20261001_0039` retains existing preference
values and adds account/operation-scoped `PreferenceSyncReceipt` rows. Both
legacy PATCH and `/api/preferences/sync` use the same PostgreSQL account lock;
concurrent independent field edits merge, stale conflicting values remain for
explicit user choice, and replay returns the original receipt. User preference
deletion cascades receipts. The HTTP contract is in `docs/api-reference.md`;
local pending state and legacy-account migration are specified in the PWA
offline contract. This introduces no background job or external model call.

### Reading position versions (2026-10-01 working tree)

Migration `20261001_0040` adds `ReadingPosition.revision` (existing rows start
at one) and subject/operation-scoped `ReadingPositionSyncReceipt`. The new
reading-position sync route checks conversation ownership before receipt lookup,
serializes account writes in PostgreSQL, rejects changed requests under a reused
ID, and returns either the applied anchor or a revision conflict. Stale identical
values converge without advancing revision. Legacy PUT remains compatible and
advances only changed positions. Conversation-scoped locking also serializes
recent-item updates. Package serialization includes the additive revision.


## Administrator account and content boundary (current)

Root directory reads aggregate statistics for the bounded current page. Deletion
uses request-key/target locks, owner-scoped resource cleanup and the worker's
canonical transaction/terminal result. Other users' resource grants survive.
Administrator full-turn and attachment reads use their own audited authorization
path; owner endpoints are not broadened. Manual insertion now queues the existing
derived-data rebuild, and message deletion supplies its actual owner scope.
See [Administration](ADMINISTRATION_CONTRACT.md).
