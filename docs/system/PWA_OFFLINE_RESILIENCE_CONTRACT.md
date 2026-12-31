# PWA and Offline Resilience Contract

<a id="asset-verification"></a>
## 大附件读取和校验

差分申请前、正式写入前各实读一次需要复用的本机原件，核对长度和 SHA-256。中途被逐出、变长、截短或同长损坏的文件不能依靠旧证明继续提交。完整下载同样核对任务返回的包摘要。归档条目还须满足目录、大小、CRC 和附件摘要约束。

开发版对大小已知且至少 1 MiB 的附件按需载入流式 SHA-256 模块。1 MiB 仅决定使用哪种实现。浏览器不支持、模块未缓存或 300 ms 内未能初始化时，使用原有的完整流式校验。初始化失败后 30 秒内不再等待该模块。读取中出错须放弃本次核验。每次读取仍受取消、账户和 30 秒无数据超时保护。

原生和兼容解压均逐次取最多 4 KiB 压缩输入，校验每段最多 256 KiB，连续工作约 8 ms 后让浏览器处理其他任务。首次安装仍会暂时同时占用解压后的 Blob 和缓存空间。见[完整性、时间和首包代价](../execution/DEEP_OPTIMIZATION_2026-12-30.md#offline-browser-cost)。

<a id="server-expiry"></a>
## 服务端制品与差分输入

服务器只受理单个对话。新下载从制品创建起 180 秒内可领取，被替换立即停止新领取。下载租约为 90 秒，传输中每 15 秒续租。发布时尝试回收旧包，常规维护再次查找已过期和被替换的包，在锁内复核路径、引用、大小与租约。忙碌时会延后释放物理空间。本机 Dexie 和附件缓存独立保留。

任务受理回滚或成功发布提交后释放差分清单。已取消、已判损坏或成功后删除失败的输入由维护补收。可重试失败保留至失败后 180 秒。原任务重试与清扫共用行锁，已失效的请求返回 `OFFLINE_BASE_CHANGED`，从本机离线下载重新核对。领取中、待接管、活动执行或无法核对归属的资料不按文件名删除。见[租约实测](../execution/DEEP_OPTIMIZATION_2026-12-30.md#offline-expiry)及[跨 4 GiB 的成本与局限](../execution/DEEP_OPTIMIZATION_2026-12-30.md#offline-large)。

<a id="account-switch"></a>
## 账号切换与原副本保护

在认证模式下，服务端身份必须与当前资料库所有者相符。换号会中止旧下载并撤销本窗口的附件链接。重新验证期间可查看原暂停回执，不能用另一账号提交、恢复或撤销。批量失败仅重试未完成目标，目录或本机副本变化时重新核对。完整和差分写入先在事务中撤下待替换记录。若新记录与保留记录或其他对话冲突，则整笔撤回。待同步内容继续按本机版本保留。见[换号验证](../execution/DEEP_OPTIMIZATION_2026-12-30.md#offline-accounts)和[历史包断网重开](../execution/DEEP_OPTIMIZATION_2026-12-30.md#offline-history)。

<a id="record-updates"></a>
## 按记录更新本机副本

首次下载、旧请求和完整重取仍用单对话 v3，浏览器继续读取 v1/v2/v3，Dexie 保持 v2。只有账户及本机基线可核对的设备在原 `POST /api/offline/packages` 发送 `change_base`，此时返回仅适用于该副本的 v4 差分包。旧客户端不能将其当完整包导入。已有 v3 无需预先建立清单，新客户端从现有记录计算。缺少必需元数据的副本走完整更新。

1. 清单含账号、对话、源 `offline_revision`、本机副本标识摘要、按字节序排序的行摘要和文件摘要。每行取表名、换行和按 UTF-16 键序排列的紧凑 UTF-8 JSON 的 SHA-256。消息含顺序、轮次、当前及批注所需版本、来源和有序渲染块。目录、检索、批注和含出现位置的附件分别比较。序列化不一致时多发该行。两组摘要都用连续 32 字节记录的 Base64 表示。请求大小随记录数增长，不随文件正文长度增长。
2. 服务端从登录身份选取目标，清单只能减少下发项。任务回执绑定账号、对话、基准、本机标识、附件档位及两组摘要。二进制清单在受保护的任务暂存文件中，受理回滚或成功交付事务提交后释放。原任务仍需授权。纳入复用范围的附件也要通过发布前的附件引用复核。任务期间保留一次数据库读取快照。
3. 当前对话有待完成的派生重建时返回 `OFFLINE_INDEX_PENDING`。有失败或撤销记录时在同一快照实查目录和检索，仍不一致返回 `OFFLINE_INDEX_INCOMPLETE`。用户可在重建完成后单独重试。六位、八位导入键和标准手工键只在前缀位置与整轮分组均可验证时直接延续。中间插入、独立回答尾部或键位不足保留重排路径。
4. 浏览器校验任务给出的包哈希、目标、附件实际字节和基线。按原摘要序列的保留位图定位要撤下的行。新行、移除项、块、目录、检索、批注、附件、笔记、阅读位置和包回执在同一 Dexie 事务发布，保留本机未同步和冲突内容。元数据随对话更新，行和原件只传差异。相同摘要的本对话文件可沿用旧缓存键，仍被引用时保留。切换下载档位本身不清理已下载原件。
5. 受理响应丢失时沿用原幂等键及原清单，收到任务号后释放本机请求清单。副本已提交但游标未推进时核对当前安装的包号。基线不匹配、清单失效或核验期间丢失文件时停止替换，提示 `OFFLINE_BASE_CHANGED`。用户重试时重新核对目标与身份并对该项请求完整包。未通过账号和版本检查的响应不能覆盖现有副本。
6. 恢复下载时，完整 v3 和差分 v4 的版本均须达到本次目录已知的版本。过旧的包按 `OFFLINE_SOURCE_CHANGED` 处理。再次读取目录前仍可能有在线编辑。下载、校验、缓存写入和事务失败均不发布半份副本。旧编号缓存须核对大小与摘要，缓存清理与枚举分批进行。浏览器可能延迟回收磁盘空间。

本地适用范围、故障样本及更新耗时见[验收记录](../execution/DEEP_OPTIMIZATION_2026-12-30.md#offline-changes)。

<a id="storage-recovery"></a>
## 本机空间不足时恢复下载

目录给出完整内容估算。下载时先核对已声明的压缩长度，写入前再按本包的 JSON、索引记录、展开的新增附件和预留空间估算。没有可用的浏览器估算时继续尝试写入。已知差额时显示短缺量，实际写入中途超额时不虚构数字。服务端失败、浏览器格式预算和本机空间不足分别处理。

空间不足会暂停队列。资料库可直接打开空间管理，设置中的「离线与同步」链接到 `/library?manage=storage`。进入时只读，已缓存和可清理量分开显示。统计失败、待同步状态未知、活动下载或筛选外仍有选中项时禁止相应批量清理。可清理量排除待同步副本，提交前复核选区和草稿。仅清附件保留正文、笔记及定位。清理后由用户重试，已受理且仍有效的任务复用原回执。见[本机切换](../execution/DEEP_OPTIMIZATION_2026-12-30.md#offline-atomic)、[竞争和续传](../execution/DEEP_OPTIMIZATION_2026-12-30.md#offline-writers)及[空间恢复](../execution/DEEP_OPTIMIZATION_2026-12-30.md#offline-space)。

<a id="sync-rejection"></a>
## 离线修改的失败与重试

开发版每轮最多取 50 项，每个实体只处理最早一项。同一对话的批次因嵌套内容校验未通过时，服务端回滚整批，返回 `422 SYNC_CONTENT_INVALID` 和从 0 开始的 `operation_index`，不回传草稿或实体标识。客户端保留被拒绝项，其他独立修改沿用原操作标识发送。

请求过大、旧版 422 或账户容量不足时可以二分已拒绝的批次。每轮所有对话合计最多追加 12 次请求。每次响应单独核对操作标识、实体、状态和版本。读回服务端快照后再在同一笔本机事务内更新队列。快照失败和丢响应保留原标识，不能拆成新操作。401 或 403 停止该轮和自动续跑，已确认的其他对话保留结果。

同步中心区分容量、内容、请求大小和真正的冲突。旧客户端留下的 `CONFLICT` 有对应冲突记录时必须先比较处理，缺少对应记录时允许手动重试。记录读取失败不得静默放行。初次注册 Service Worker 后直接准备离线页面，已有客户端仍执行兼容性和更新检查。Dexie 版本和历史包不变。

<a id="offline-shell-dependencies"></a>
## 切换账户后断网启动（2026-12-29）

经过登录页的站内跳转后，当前 DOM 可能只列出部分脚本。Service Worker 从准备缓存的 `/library` HTML 补齐同源 Next.js 脚本和样式，连同页面、搜索和附件预览依赖全部写入成功后才切换版本。预览组件加载期间短暂插入的脚本也纳入清单。旧清单缺少页面依赖时可在联网后修复。准备失败保留上一个可读版本。

已有完整副本时，断网打开不发起后台更新。恢复联网后重新核对。账户缓存仍按身份隔离，退出清理、Dexie v2 和离线包 v1/v2/v3 的规则不变。

<a id="package-scope"></a>
## 单对话包与目录版本（2026-12-28）

`GET /api/offline/catalog` 返回当前账户的完整可下载目录。`POST /api/offline/packages` 只接受一个对话，受理回执与 `.crpkg` 中的 `catalog_revision` 分别按受理时、生成快照时的该对话及直属项目计算。只有一个可下载对话时，未发生修改的目录与包版本相同。其他对话的变化不再改变该包的版本。客户端按每个对话的 `offline_revision` 决定是否更新。

旧设备可以发送完整的 `known_revisions`。键和值仍须满足 UUID、非负整数校验，只有目标项参与幂等比较、入队和打包。未变化的对话返回空增量。包中不列同项目的其他对话，项目归属与对话不一致时不导出该项目及其说明。Context 包和依赖摘要也检查同一归属。浏览器仍能读 v1、v2 和 v3 包，Dexie 库版本和既有副本不变。

下载返回 429 或 503 时提示服务器忙，连接中断时提示检查网络。两种情况均暂停队列并保留已受理任务，用户重试时从当前项重新下载。制品过期时只重建相应的未完成项。

<a id="copy-management"></a>
## 本机副本与空间管理 — 2026-12-12 本地候选

`/library` 的项目和未归类列表只收录已下载副本，按本机快照归组。在线移入某项目的对话
不会因此被本机的项目清理或更新选中。侧栏的更新范围也仅限本机已有副本。

| 入口 | 范围与操作 |
| --- | --- |
| 已下载 | 按标题、项目或状态找副本；打开、更新所选、移除本机副本。 |
| 下载对话 | 仅列在线目录中尚未下载的对话。可跨页多选或全选筛选结果；筛选外的已选数量单列。下载可选正文和附件信息、小附件（≤10 MiB）或全部可用附件。 |
| 空间管理 | 按副本或附件大小排序。只清附件保留正文、笔记和阅读位置。基线可核对时只补目标档位缺失或损坏的原件，完整重取会重新传输该档位原件。 |

区分三种大小：在线目录是完整内容估算，不是增量流量；本机副本约为关联记录序列化
后的 UTF-8 大小加可读附件缓存的字节数，当前键与旧键不重复计入同一附件；侧栏站点用量
来自浏览器估算，还包括应用资源等。副本估算不计数据库内部开销，也不承诺能释放等量物理空间。
离线 ZIP 只是传输格式。导入后正文等在 IndexedDB，附件原件在 Cache Storage，不依赖磁盘目录。

选择下载或更新先核对账户、本机时间与版本、远端范围和估算；确认后复核，通过后在同一事务
写入逐对话任务。取消不入队。保留设置中的全量操作、清单、原有队列暂停与重试语义。
跨筛选下载和更新保留全部勾选，确认入队后仅取消已入队对话的勾选。单行清理也只取消实际处理的
副本。若选择包含筛选外的对话，「已下载」和「空间管理」暂停批量移除和批量清附件，清除筛选
即可复核所选范围。下载状态读取失败时可在管理器内重试，保留筛选和选择，不重新提交下载。
管理器与侧栏清理只影响本机，未同步修改先到「离线与同步」处理；确认期间新增草稿、替换
副本或存在阻塞下载时不执行清理。清理后通知打开的资料库刷新，不在通知中发送对话数据。

实现入口：`apps/web/features/offline/copy-manager.tsx`、`use-copy-actions.ts`；
回归见 `apps/web/e2e/library-offline.spec.ts` 和 `apps/web/e2e/offline-copy-manager.spec.ts`。合成目录与 ZIP 用例不认证生产账号或发布。

## Explicit content download scope — local candidate, 2026-12-08

Opening/reconnecting Library only checks remote revisions; it does not enqueue
every changed local conversation. Already accepted jobs still resume under the
existing receipt, pause and writer rules. This is not a change to application
shell caching, local edits/outbox sync or account access policy.

New Library/Offline Center requests default to complete text and attachment
metadata, without fetching originals. Existing tasks keep their requested mode;
lower-tier refreshes retain previously cached matching originals. Single
conversation requests stay direct. Project/all requests review the changed
conversation count, file policy and full-content estimate (not exact transfer
bytes), then recheck the stable ID set before writing a queue record. Cancel or
changed scope admits nothing. Saved checklists retain their explicit frozen
selection and existing per-conversation execution. No arbitrary new batch cap,
package format or Dexie migration is introduced.

The actual queue/Dexie/component matrix passed; the supplementary production-build
PWA run was blocked at its unauthenticated fixture by another local API's auth
mode, and the isolated server restart was unavailable. It is not a successful
PWA release gate. [Evidence and remaining acceptance](../evidence/table-archive-offline-2026-12-08/README.md).

## Bounded generation observation — source candidate, 2026-11-15

A child first observed processing is polled every250ms for at most5 monotonic
seconds. Later processing and queued/cancelling/unknown states keep the
existing1-second cadence; progress changes do not renew the fast window.
Unchanged generating state/progress does not rewrite its Dexie record or emit
another UI-change event. This removes serial completion-observation gaps,
not a worker execution limit. One HTTP read at a time, request/body deadlines,
one browser writer/worker, child receipts and v1/v2/v3 atomic publication remain.
The original21-real-copy/60-second case and470+restore1 CI gates remain.
See the [current ledger](SMALL_HOST_IMPROVEMENT_STATUS.md).

The source worker candidate samples only supervised PostgreSQL offline UI
snapshots at1 second, with explicit results forcing a publication attempt.
Phase accounting and every business/stop checkpoint remain; canonical status,
execution generation and the monitor's commit fence still govern publication.
SQLite, legacy direct calls and other task types keep their reporting behavior.
Process-exit observation and no-op recovery admission are documented in the
[observability contract](OBSERVABILITY_CONTRACT.md), including the bounded
healthy post-exit handoff window. Early Windows 21-copy probes exceeded
60 seconds. See the [later browser measurement](../testing.md#offline-scope-20261228)
for the same test with single-use interpreter preparation.

## Per-conversation recovery — released 2026-11-11

Exact `3564cbf` / CI `42828329240` is deployed. The full CI PWA gates and the
separate twelve-combination recovery matrix passed; this does not establish
physical-device or authenticated production-user acceptance. See the
[release receipt](../execution/RECOVERABLE_OPERATIONS_RELEASE_2026-11-11.md).

The existing account-scoped settings records optionally add child results,
enqueue order and a shared-failure pause flag. No new table, Dexie version,
package format or migration is introduced. v1/v2/v3 remain readable.

- The saved cursor counts processed children, not successful copies. An
  independent malformed, expired, over-capacity or failed-generation child
  retains a reason and yields to its siblings. A batch with any unresolved
  child remains failed/needs attention even at100% processing progress.
  Content/asset integrity failures never publish a partial child.
- Network, authentication, rate/busy, browser quota/storage and server asset-I/O
  failures pause later local downloads. Retry is explicit; enqueue/auto-refresh
  does not silently reset a paused record. Explicitly stopping that item keeps
  its copies/failure and old server-cancellation receipt before allowing later
  work. An unavailable/forbidden target still needs a fresh, confirmed scope
  review; it is not silently skipped or counted as complete.
- Retry preserves completed children, including legacy committed prefixes,
  and retains the original receipt for an uncertain admission/download. A known
  failed package gets a fresh receipt. Capacity failures are not pointlessly
  regenerated by the same retry; a mixed failure can retry its other children.
  Ordered enqueues use a local sequence to disambiguate same-millisecond tasks.
- Capacity/quota recovery can explicitly reduce remaining work to small files
  or complete text plus attachment metadata. Confirmation names the omissions.
  Successful children retain their original asset policy. A changed policy
  cannot erase an uncertain old admission's cancellation intent. A stale
  confirmation or account switch cannot change a newer attempt.
- Existing per-conversation transaction, package identity, integrity and quota
  checks are unchanged. Old copies remain until a complete new child commits.
  A shared paused queue no longer prevents deliberate local-space cleanup merely
  because other rows are queued; the existing account writer lock and active
  writer recheck still protect cleanup. Pending edits retain their old guards.
- Header/control reads are finite. Body reads use a30-second **inactivity**
  deadline per chunk, not an overall deadline that rejects a progressing slow
  copy. Abort interrupts a stalled read; failed/unread bodies are cancelled
  before processing another child. Fixed512/256/512MiB budgets are unchanged.

The sync-center ledger and Library expose completed/failed/unfinished counts,
the stopped conversation, paged failure reasons and in-place recovery controls.
Child Task Center links resolve the containing local batch even after retry.
Local tests use synthetic sources; the12-combination browser gate exercises real
API client/queue, Dexie, Web Locks, package decoding and v1/v2 replacement with
controlled HTTP/identity. This is not full authenticated PWA-shell or physical-
device acceptance. See the [implementation ledger](../execution/RECOVERABLE_OPERATIONS_2026-11-10.md).

## Optional image geometry — released 2026-11-07

New v3 attachment snapshots may add `image_geometry_v1` (source SHA and
orientation-corrected original width/height), separately from saved
`image_display_v1`. Existing geometry is copied without reading every source.
Both fields are validated on ingestion; absence/invalid optional values does
not reject old packages. Existing v1/v2/v3 readers and Dexie v2 are unchanged.
An old local copy keeps its snapshot until normal explicit update; online image
caches never overwrite it. Browser decode can supply session-only fallback.
See [image contract](IMAGE_READING_STABILITY_CONTRACT.md) and
[implementation verification](../execution/IMAGE_NATURAL_FLOW_2026-11-07.md).

## Current contract — implemented 2026-11-05, deployed 2026-11-06

Exact `67e6336` passed complete CI `42043078359` and was separately deployed.
This does not establish the user's real 47-conversation update or physical-device
acceptance; see [release boundaries](../execution/RECOVERY_CONSISTENCY_RELEASE_2026-11-06.md).

Explicit trusted-browser access is independent of online expiry, while account
isolation, deliberate lock/logout and known security revocations remain enforced.
Cached shell startup is local-first and rejects login redirects as replacements.
Per-conversation download completion updates visible lists without changing Reader
identity. See [current contract](COMPREHENSIVE_OPTIMIZATION_CONTRACT.md); earlier
expiry-lock sections apply only to legacy unupgraded permission. Dexie v2 and
offline package v1/v2/v3 compatibility are unchanged.

## Reader attachment projections — 2026-11-03 source candidate, not released

Offline search and locator resolution read canonical block text/coordinates
without fetching media blobs or creating object URLs. A paged block read slices
its requested page before hydrating attachment occurrences; it deduplicates
attachment IDs within that projection and does not write hydrated URLs back
into Dexie. Complete-turn Reader semantics, account/access fences, v1/v2/v3
package reads and Dexie v2 remain unchanged. Source regressions are recorded
in the [completion audit](../execution/ux-audit-reader-zip-completion-2026-11-03.md);
browser/PWA and real-device performance acceptance remain user-owned.

## Large offline refreshes — 2026-11-01 baseline locally verified; source follow-up pending user validation

An all/project refresh freezes its changed conversation IDs and processes one
conversation package at a time. Each child uses a persisted idempotency key;
after a child package passes existing integrity/schema/quota checks and commits
through the existing atomic import transaction, the parent cursor and known
revision advance. Resume continues at that cursor. A crash after the child
commit but before cursor persistence may safely re-import that same child;
it does not mark the remaining conversations complete. This is per-conversation
atomicity and resumability, not rollback of the entire multi-conversation batch.
Old full-package records are converted on new-download reuse, direct retry,
or active-record resume; any
possibly admitted legacy server task retains a separate cancellation intent
under its old idempotency key.

An unavailable target is not an ordinary retryable error. The generic retry
action remains disabled, while the explicit scope-review action is allowed to
continue only after its confirmed target list still matches a fresh catalog
plan. Confirmation then creates a fresh resumable child list and idempotency
receipts from the current plan while retaining already committed local copies.
This prevents a review button from silently skipping a deleted or inaccessible
conversation, or from re-queuing a newly included target without a receipt.
Account ownership is rechecked across catalog reads and the confirmation
dialog. If the reviewed plan becomes empty or changes before admission, the
action reports that outcome explicitly; it does not mark unavailable targets
complete or discard existing local copies.
An already-empty review stops before displaying confirmation: no currently
available conversation needs updating. It does not imply that every original
target remains available, and does not restart or mark the old batch complete.

Before buffering or expanding a child archive, the browser enforces current
limits of 512 MiB compressed, 256 MiB per ZIP entry and 512 MiB total expanded.
Over-limit packages receive terminal `CAPACITY`, preserve the previous local
copy and do not offer a futile retry/rebuild. The existing v1/v2/v3 package
readers, Dexie v2 and per-conversation import transaction remain in place.
These fixed budgets bound allocations but do not constitute streaming import
or prove safe processing of every unusually large single conversation; a
chunked/versioned protocol remains future work if such a child exceeds limits.

The PWA regressions cover 47 small synthetic child packages, mid-batch network
retry with committed progress retained, three legacy-record recovery entrances,
an actual JSON larger than the observed production maximum conversation,
oversized-response/entry rejection and mismatched-child protection. The large
synthetic case imports 18 messages and 18 blocks through real browser
decompression, JSON parsing and IndexedDB writes. The original production
archive and real attachment/Reader behavior are not replayed. Local browser
verification passed all 28 PWA negative cases with headless Edge; CI and
deployment acceptance are pending. See
[`OFFLINE_LARGE_PACKAGE_DIAGNOSIS_2026-11-01.md`](../execution/OFFLINE_LARGE_PACKAGE_DIAGNOSIS_2026-11-01.md).

## Account tag snapshots — 2026-10-30 released in 127eae5

New v3 packages may contain optional conversation `tags: string[]`. They are
read-only account-owned name snapshots, not another tag editor or authority.
Tag membership/rename/delete increments affected offline revisions. Import is
atomic with the package; v1/v2/v3 remain readable, missing tags do not erase an
existing local snapshot, and deleting the offline conversation removes its tag
settings. Dexie stays at version 2. No `.cr` shape or old local data is replaced.

Cached `/library` HTML and deep-link hydration both start with navigation
readiness false. Layout applies the requested selection before interactive
paint and then records readiness; a later destination invalidates it again.
This avoids closing an already-interactive initial sidebar or deriving a
different first-render attribute from the cached page's missing query.

## Offline transfer and reading views — 2026-10-30 released

Offline package downloads now acquire a persisted, short-lived transfer lease
under the artifact row lock before returning the response. The ASGI response
renews a 90-second lease every 15 seconds and releases it on completion,
disconnect or cancellation. It disables pathsend so the lease covers actual
file reads, not merely response construction. Post-commit superseded-file
cleanup and cleanup-candidate snapshots exclude active leases. Expired leases
do not retain files. This closes a reproducible headers-to-open cleanup race;
the original reported browser failure lacks a network trace, so its exact cause
is unproven. No permission, artifact validation or package format is weakened.

Offline checklists store explicit scopes/IDs and asset policy on the server,
not a claim that another device has downloaded them. Running freezes those IDs
into the existing queue and retains the existing failure/conflict contracts.
The new account feature metadata is not serialized into `.cr` or offline
packages. Offline package v1/v2/v3 and Dexie v2 stay compatible and unchanged.

Turn folding follows authoritative complete turns and keeps stable real DOM
message/block nodes. Navigation expands the target before layout measurement;
folding does not change export counts or canonical body. Global search reading
queues are short account-isolated session state, at most 100 content-free target
URLs plus a validated search-return URL, with two-hour expiry. They do not
replace Reader authorization or exact version/range validation, and no
programmatic navigation marks a reading-list item read.

## Mounted Reader alignment at scroll boundaries — 2026-10-28, source only

Navigation measures the selected real element or exact text Range each frame.
It normally aligns within 24px of the requested reading line. A short mounted
window may make that line unreachable: only the actual clamped scroll endpoint
can also qualify, with the selected anchor visible inside the viewport below
its scroll padding. Merely visible but still scrollable, offscreen, occluded
or zero-height targets cannot use this exception. Content growth re-evaluates
reachability; three consecutive frames and at least 240ms of stable layout
remain required. Cancellation still retires the attempt, and a missing/stale
text anchor remains a disclosed fallback, never an exact text pulse.
The text index excludes explicitly marked renderer-only
`data-markdown-copy-ignore="true"` UI as well as annotation overlays: a code
language label or manual-copy recovery text is not canonical block content.
Legacy quote/context recovery is retained; this is not a general proof of
all Markdown-to-canonical text equivalence.
No URL, package, Dexie, canonical identity or user-scroll semantics change.
The exact source correction is included in the accepted `0d1efac` release; see the
[verification boundary](../testing.md#searchrecovery-release-ci-correction--2026-10-28).

## Reader completeness and recoverability additions — 2026-10-28, source only

The current Reader/search surfaces keep bounded resource budgets while exposing
their continuation state. Remote and offline current-conversation search use
offset pages and `has_more`; a scoped query reset cancels old requests, clears
cached pages even for a closed panel and refetches active queries. A matching
content-change event also retires the current navigation intent. A document may still
return at most 100 canonical matches, but `matches_truncated` is explicit.
Offline totals use bounded worker lookahead: `total_is_exact=false` denotes a
lower bound, not a full count. These are never claimed to be server totals.

TOC panels use infinite pages for owner and Share data, while preserving the
existing real-DOM anchor navigation and local fallback during an initial read.
An empty successful page replaces stale cached headings. Appending a TOC page
or publishing cached headings does not recenter an unchanged active row. A
changed active heading, scope or row/container DOM identity may still center
it; the Reader's explicit navigation contract is unchanged. Offline file
references after the first three are revealed through an explicit
keyboard-operable control; expanding them does not fetch an attachment preview.

Comment drafts are stored in the existing account-scoped Dexie settings table
with conversation, repository mode, tab identity and compare-and-swap version.
Rapid return to a conversation waits for its previous coalesced persistence
queue. Recovery is explicit and never replays an uncertain server write. A saved
baseline removes only the matching draft; conflicts and deleted annotations
remain recoverable or discardable in the workspace. Draft persistence failure
keeps the in-memory draft and the leave-page guard. A failed discard retains a
delete intent with its original CAS baseline in the same runtime, retries it
before hydration, and blocks stale recovery while deletion remains unconfirmed.
The workspace retains its leave-page guard. This intent is not durable across
a forced full reload or crash when storage failed; it is not a persisted
tombstone or cross-tab collaborative editing. The pending-changes recovery
export also includes comment drafts.

The conversation list uses bounded pages and distinguishes loaded rows from
remaining rows; bulk selection explicitly covers loaded data only. Custom
ordering requires all pages and no more than the API's 500-ID contract rather
than partially reordering a loaded subset. Descending custom views reverse each
equal-priority group (pin status and pinned timestamp) into canonical ascending
rank before saving; crossing priority groups is rejected because manual rank
cannot override them.
Attachment uploads retain stable
per-file state, continue after a single item failure, support cancel of the
in-flight item and retry failed items without silently re-finalizing completed
receipts. Cancelled batches retain uploaded receipts behind an explicit add
action; unknown confirmation is checked against current files and session
receipts before retry, and an expired session requires a new upload. Complex Office/ODF/ZIP previews report the exact bounded category
when parsing stops and keep original download as the completeness authority.
Attachment rename updates affected search documents and offline revisions,
including the owning conversation for an unplaced attachment, in the same
transaction. A derived-write failure rolls back the rename; a normalized
same-name no-op does not rebuild or advance revisions.

The implementation record is
[here](../execution/UX_AUDIT_COMPLETENESS_IMPLEMENTATION_2026-10-28.md). This
is source-only and unverified: no local tests, browser, service, database, CI,
commit or deployment acceptance is claimed. See the
[follow-up verification boundaries](../testing.md#completeness-follow-up-optimization--2026-10-28-source-only).

## Search lifecycle and replay — 2026-10-27, source only

Library search distinguishes URL restoration from an explicit repeat activation.
Equivalent conversation/version/block/range/panel targets get an in-memory
sequence without another `router.replace` or RSC/document navigation; query
ordering and display-only settings do not define a new target. Changed targets
still route normally. An initial changed offline route can fall back to cached
HTML and reset the transient Library query; query persistence across that
document load is not claimed.
Panel open flags are display-only when precise entity identity exists; legacy
panel-only links still distinguish files from annotations.
Reader consumes that intent through its existing navigation owner and real DOM
anchors, without adding URL nonces or widening its remount key. Ordinary bookmark
restoration remains the initial navigation. File/annotation activations reveal
filtered-out targets; files refocus a committed row without opening a preview or
download. Annotation single-item review aligns once per activation after data
and filters settle, retaining drafts, reading mode and later manual browsing.

The index input is a read-only projection. Local annotation entities, including
tombstones, supersede persistent documents with the same conversation/entity ID.
Identifiable legacy-only duplicates collapse, but distinct entities are not
merged by text. Known legacy ID prefixes can supply missing annotation metadata;
opaque records whose identity cannot be inferred remain for compatibility.
Projection never deletes imported documents or pending local edits.

LibraryShell observes transactional snapshots of search documents, annotations
and notebooks, not outbox or reading-position events. Notifications invalidate
visible hits immediately and coalesce rebuild requests for 80ms. Initialization
is serialized; index/query generations retire old snapshots, timers and replies.
Refresh reads do not scan the full message table. Captured access/database
identity is checked at asynchronous boundaries; auth transitions/unmount retire
work, and existing explicit retry can reattach a failed/retired watcher. Local
conversation read success remains independent of optional index availability.

Rebuilds still process the full corpus; no measured latency, incremental-index,
large-library performance or all-panel cache-freshness guarantee is made.
At this checkpoint current-conversation pagination/truncation was deferred;
the 2026-10-28 source-only section above supersedes that boundary. Packages v1/v2/v3,
Dexie v2, Share, canonical data and reading-position semantics are unchanged.
The [record](../execution/SEARCH_LIFECYCLE_2026-10-27.md) and
[regression boundaries](../testing.md#search-lifecycle-and-replay--2026-10-27-source-only)
are source-only; tests, real liveQuery/browser and CI acceptance remain pending.

## Scoped search and Library targets — 2026-10-27, source only

The in-memory FlexSearch worker applies conversation/type/role conjunction
before the exposed result page and lookahead limit. The initial compound-tag
implementation was superseded during the 2026-10-28 release correction:
FlexSearch 0.8.212's tag path silently clips content candidates to 100 before
intersection. Scoped queries now use an explicit positive indexed-corpus bound,
then filter IDs against the existing document map and deduplicate before paging.
There is no separate text index or duplicated scope membership per conversation.
Replies still disclose only the bounded total/continuation contract. This fixes
scope starvation, not the engine's lexical behavior or large-corpus query memory;
the broader internal scoped candidate work is not a performance improvement.

Current-conversation queries search content, not conversation titles or internal
type strings. Global Library search retains titles. An attachment's own filename
remains file content even if an older record contains only an extract in its body;
annotation quote/comment search still navigates by the saved annotation anchor.

The Library sidebar and offline Reader share canonical target projection.
Body links carry version/block/range identity without excerpts; files and
annotations open their existing panels, always on `/library`. Missing blocks
retain message-level fallback; indexed versions are preserved and optional legacy
versions may fall back to the local current version. Query/result/route changes,
unmounts and newer selections retire old pending activations; failed reads retain
copies and allow explicit retry. Existing offline-access fences remain in force.

Dexie v2, packages v1/v2/v3, Share and stored user data are unchanged. The
[implementation record](../execution/SEARCH_RECALL_OFFLINE_2026-10-27.md) and
[authored regression boundaries](../testing.md#scoped-search-and-offline-entries--2026-10-27-source-only)
are source-only: no local test, browser or CI acceptance is claimed.

## Library download-status subscription — 2026-10-15, source only

The Library's local `listOfflineDownloads()` subscription has an independent
read-error state. A failed subscription removes only the UI's unverifiable
progress and persisted-failure projection; it does not cancel, mark failed or
retry a background download. The surface says that a download may still be
running and offers a status-only Retry that creates a new subscription.
Successful emissions clear the read error and retain the existing completion
refresh, failure selection and progress mapping.

The [report](../execution/ux-audit-offline-library-download-status-read-2026-10-15.md)
owns source evidence and authored, unexecuted regressions. Dexie v2, offline
packages v1/v2/v3, worker/cancellation/retry semantics, canonical data and API
contracts are unchanged; liveQuery/browser acceptance is not implied.

## Library local read feedback — 2026-10-15, source only

The Library distinguishes local conversation/message loading, successful read,
initial failure and retained-view refresh failure from search-index availability.
It does not declare an empty library before a successful local list read.
Successful local rows can remain visible while refreshing; failed refreshes
retain the last read rows and offer an explicit local Retry through the existing
serialized reload path. The local read does not delete copies on failure.
Search auxiliary reads/initialization remain separately reported, and catalog
download deep links retain their existing availability.

The [report](../execution/ux-audit-offline-library-local-read-state-2026-10-15.md)
owns source evidence and authored, unexecuted regressions. This is not a
React/IndexedDB/browser acceptance claim. Dexie v2, packages v1/v2/v3, original
content, search corpus, selection, downloads and cleanup contracts remain.

## Adaptive import-session restore — 2026-10-15, source only

The browser-saved adaptive import-session UUID is retained across a transient
restore-read failure. The Import surface reports restoring/error/ready state
separately from commit and import-status state, and its Retry reopens only
`getAdaptiveImportSession` for the same UUID. Confirmed terminal session states
and explicit new-file selection may remove the pointer; an unconfirmed read
error may not. No import, worker, canonical-data, package, Dexie or API
contract changes are implied.

The [report](../execution/ux-audit-import-session-restore-recovery-2026-10-15.md)
owns source evidence and the authored, unexecuted regression. Browser/API/
sessionStorage remount acceptance remains pending.

## Task Center recovery — 2026-10-08 worktree, not deployed

Offline Task Center rows open the existing Offline & sync panel. Opening it does
not admit or retry a download. Server task status describes packaging, not whether
this browser has imported the package. The generic server-only Retry/result ZIP
actions are replaced by this entry; the legacy APIs and download URLs remain.
Cancellation there is explicitly labelled Cancel server generation. Local download
cancellation and retry remain in the sync panel with their existing semantics.

Task responses add nullable `offline_target`: scope, corresponding conversation
or project ID, and `include_assets`. Only allowed values are projected from owned
offline-package jobs; malformed/legacy payloads return null. It is navigation
metadata, not authorization. Admission rechecks source ownership and computes
known revisions from this device, never from another device's historical job.

The panel first finds the exact job, then a local retry with the same scope and
attachment mode. It opens the matching state and 20-row failure page, focusing
the actual row without overriding intervening keyboard/pointer navigation. A
completed local record offers the Library route. Without a local record, valid
target metadata offers an explicit Download to this device action through the
existing enqueue pipeline. Missing metadata keeps a manual Library route. Catalog
failure, offline state and empty/deleted/unavailable sources cannot silently start
that targeted download. Users can choose the attachment mode before admission.

Successful recovery does not rewrite the historical failed server job. Task
visibility still follows existing retention; local-copy availability is separate.
No Dexie/package version, persisted task model, canonical content or Share change.
The [execution record](../execution/offline-task-recovery-2026-10-08.md) separates
33 passing API checks from the unexecuted browser persistence/focus cases.

## Attachment copying — 2026-10-08 worktree, not deployed

Recognized server attachment failures use `OFFLINE_ASSET_INTEGRITY` and
`OFFLINE_ASSET_IO`. The download record stores only admitted categories, with
legacy exact-message support and GENERATION fallback. Both Offline Center and
Task Center render localized recovery guidance; Task Center does not assert local
copy retention. Manual retry obtains a new generation job for either category.

Retention wording requires an explicit local-copy boolean. The sync center checks
the displayed failure page against account-local conversation/project indexes;
an unrelated copy does not establish retention for this download. The library
uses the same scope distinction. Cancellation without a matching copy and generic
operation failures do not claim that a readable copy exists. No new stored fields,
Dexie version, message writes or attachment changes are involved. Browser acceptance
of this follow-up remains pending; see the dated offline-error-guidance record.

Offline package asset copying uses bounded 1 MiB reads and verifies the actual
written byte count and SHA-256 against canonical asset metadata before publication.
Missing/unreadable or mismatched files fail the task and discard staging without
replacing the previous successful artifact. Large files offer throttled progress
and cancellation checkpoints between chunks. Repairing the source allows a new
download attempt. This is independent of browser cache validation and DB snapshots.

## Package source snapshot — 2026-10-08 worktree, not deployed

PostgreSQL offline packaging reads canonical metadata, messages, search, notes,
anchors, Continuation and asset metadata in one read-only REPEATABLE READ snapshot,
reusing `archive_read_snapshot`. Worker progress and artifact records use the
original publication session. Progress commits cannot reset the read snapshot.
Concurrent edits remain available for the next update rather than mixing into
this package under an older revision. SQLite keeps its existing session behavior.
Snapshot exit closes the extra read connection on success/error. Filesystem asset
bytes remain governed by the existing asset storage lifecycle.

## Source revision concurrency — 2026-10-08 worktree, not deployed

All current offline revision increments use `bump_offline_revision`, a deferred
database expression evaluated at the existing transaction flush boundary. Stale
ORM instances cannot overwrite another transaction's increment. Multiple queued
increments accumulate; after flush, reads return the persisted integer. Rollback
reverts the source and its revision together. No package or Dexie version changes.

Message source and cleanup locking uses PostgreSQL NO KEY UPDATE, serializing
source mutations while permitting search-document FK KEY SHARE checks. Full FOR
UPDATE locks here can deadlock independent edits rebuilding the same conversation's
search index. Revision and existing source-version conflict checks remain separate.

## Download recovery — 2026-10-07 worktree, not deployed

Local download cancellation can run without a network connection. It settles under
the existing account download lock only after the importer has stopped; an already
committed package wins a late cancellation. Network loss without cancellation keeps
the existing resumable state. Status text reports the offline pause.

Server cancellation intents live in the existing account-scoped settings store
(`offline-cancellation:`), independently of later retries of the same local row.
Unknown admission receipts replay the original idempotency key. A separate browser
lock coordinates acknowledgements without holding up local cancellation/cleanup.
An HTTP 409 clears an intent only after a fresh owned task query proves a terminal
state (the server may have completed generation before cancellation arrived).
Requests have a 15-second bound; automatic attempts stop after five with backoff,
retaining a manual retry in the sync center. Authentication generations and existing
database fences still apply. No background retry is treated as a confirmed response.
If a newer download has already completed while an earlier cancellation failed,
its recovery row offers server-cancellation retry only, not an ineffective
download retry. Clearing the acknowledged intent does not replace the saved copy.

Malformed packages rebuild with a new admission key; network and local write/quota
failures reuse their existing job/package. A transaction and per-attempt revision
prevent concurrent retry clicks from replacing another active attempt. Existing
records without the additive revision field read as attempt zero.

Library reads persistent failures as well as active/completed states. The first-copy
screen exposes the same specific error/retry without requiring a user to open its
sidebar. Sync-center pagination clamps to a valid page after live counts decrease;
outdated resource-check promises cannot overwrite a newer list.
Desktop Open library expands the sidebar and focuses its search; it is hidden when
that sidebar is already open. A failure displayed for the selected first-copy
screen is suppressed only when the desktop sidebar would repeat the same message.
Other sidebar errors and mobile drawer feedback remain visible.

These changes do not alter Dexie version 2, offline package v1/v2/v3, canonical
content, personal preferences or Share. All six real-browser recovery cases passed
after fixing the terminal-cancellation boundary and restoring test disk capacity.
They verify actual IndexedDB rows, original admission keys/server jobs, retained
intent after a failed status query, and deleting a cancelled browser copy without
deleting the server conversation, and bounded/manual retry after a later successful
download. Related authentication and sync tests passed. Default PWA reported
135 passed / 329 conditional skips, and the instrumented negative matrix 17 passed
with no skips. The dated audit retains initial
failures and identifies test-fixture corrections separately from application fixes.
No deployment/CI has run for this worktree.

## Cleanup after completed downloads (2026-10-04)

Copy/attachment cleanup checks durable active downloads before acquiring the
account's download lock. With no active job it waits up to 2.5 seconds for the
coordinator's short idle scan or terminal-state handoff, instead of reporting a
false active download. After acquiring the lock it rechecks the account and active
jobs under the existing sync lock; pending-change fingerprints still protect
deletion. Active downloads remain blocked and a busy lock times out without
clearing data. No Dexie version or package format changes.

## Context export after actual ingestion (2026-10-03)

Offline v3 optionally stores per-message `annotation_versions`, conversation
`project_context` and attachment source metadata in existing Dexie v2 records.
Only the requesting subject's live annotation anchors are packaged; current
Reader data is unchanged. Project-description changes increment offline revisions.
Offline Context/CanJSON export includes anchor versions only when their annotations
are exported and filters notebook references accordingly. Legacy missing history
preserves quotes and original unavailable locators without linking to a newer body,
with an actionable post-export notice. The Raw manifest extension
`chat_reader_offline_snapshot` reports missing anchors and project-context availability.
Project context follows the description option and is supplementary to message hashes.

Metadata-only export preserves attachment digests and locators, independently of
binary inclusion. Actual-ingestion browser tests start with a Normalizer transcript,
then use online Context export, real worker packaging/download and app ingestion,
disconnect and reload before exporting again. Body/locator fingerprints, complete
canonical references, old anchor text, attachments, source metadata, descriptions,
notebook and saved Current/Index bytes pass. A separately identified legacy test
removes optional members from the downloaded package; it proves absence handling,
not an actual old deployment or the entire v1/v2 compatibility matrix.

## Continuation reading and local drafts (2026-10-03)

Source-only follow-up (2026-10-15): the read-only offline Current/Index panel
distinguishes pending and failed reads from successfully confirmed missing
conversations or optional members. Missing Dexie rows resolve to null. Transient
refresh errors retain matching cached content with a previously-read-copy notice;
read errors reporting locked access hide it. A local Retry is disabled while
fetching and does not cancel/restart an existing read. The query captures its
database, checks current database ownership before reading and fences the awaited
result by offline access generation. Existing account/conversation keys,
`always` mode, member/source choices and Index navigation are unchanged.
The [read-state report](../execution/ux-audit-offline-continuation-read-states-2026-10-15.md)
owns authored, unexecuted regressions. No browser/storage/focus/anchor or resource
acceptance is implied; older happy-path evidence below does not accept this repair.

Cached Index references navigate through the offline complete-turn Reader; an
explicit destination cancels any startup reading-position restore. Disconnected
browser coverage now includes an unloaded 220-block message, followed by reopening
Index with its selected tab retained and exporting actual cached Context bytes.

Online Current/Index editors persist working drafts in the existing account-scoped
settings store. They do not add a Dexie version/store or enter a downloaded
conversation package. Drafts count as pending local work for signout and cleanup;
scoped deletion includes only the selected conversation's drafts. The sync center
lists them separately and opens the corresponding online member. The recovery ZIP
includes `continuation_drafts` metadata and actual `continuation-drafts/N/current.md`
or `index.json` files. No outbox operation is created and drafts are never silently
published. Storage guards/identity epochs protect queued writes. Authenticated
browser tests cover real worker copies, expiry/reload retaining locked bytes,
different-account isolation and explicit same-owner draft recovery. At 375px,
injected IndexedDB write/delete failures preserve durable or in-memory text;
server-save success followed by failed local cleanup exposes the retained draft.
Scoped removal exports only that conversation's draft. Signout rejects an outdated
export after another tab changes a draft; failed logout retains local data, and a
successful retry clears the account's database. These are fault-injection tests,
not a claim that physical disk exhaustion was reproduced in the browser. Counts
and full release limits are in the dated execution record.

## Source display metadata (2026-10-03)

New v3 offline messages optionally include `source_refs`: source identity plus
allowlisted model/timestamp and conversation header display fields. The existing
Dexie v2 message records retain them; legacy v1/v2/v3 records without this field
remain valid. Offline CanJSON/Context export emits these as canonical `source_ref`
records and declares their presence in the outer manifest. No raw provider payload,
new database store, or personal Skill is added. API tests verify Normalizer import
through real offline package creation; disconnected browser tests verify cached
metadata in downloaded Context bytes. Actual-ingestion parity now also covers
Normalizer metadata as described above.

## Context files (local migration, 2026-10-02)

Offline export defaults to `context`; CanJSON and Markdown remain selectable.
The Context ZIP is independent of the attachment checkbox. Cached Current/Index
can be included or omitted; digests/limits are checked before inclusion. Unreadable
derived files fall back to Raw-only. The manifest uses
`extensions.chat_reader_continuation_export` with explicit unverified inclusion
or omission status; protocol claims, when supplied in cached metadata, remain
source claims. Content is not semantically assessed. Metadata-only attachment
policy is explicit. Canonical rows are read in one Dexie transaction; available
attachment bytes must match their declared digest. The aggregate bundle size
limit includes Raw and derived members.

Disconnected browser evidence verifies actual ZIP member bytes/checksums and
Raw-only choice; actual-ingestion parity evidence is described above.

Offline package v3 conversation metadata optionally contains `continuation`:
version 1, generation, revision ID, timestamp and current/index member text,
SHA-256 and byte sizes. Only selected saved files are included, never personal
Skills, returned ZIPs or candidate history. Direct file updates increment the
conversation offline revision; catalog estimates include selected member bytes.
Missing or corrupt server files fail package construction rather than silently
publish an incomplete update.

The importer checks optional member shape, limits and digests before its existing
transaction, then stores the result on the conversation record. No new Dexie
version or store is introduced; absent fields in legacy v1/v2/v3 remain valid.
Existing account-scoped storage and protected transactions cover these bytes.
The Reader entry beside annotations opens a read-only cached view. Local queries
run without network availability; upload/edit remain online operations.

Current evidence covers backend packaging/revision changes, disconnected desktop
view, parser contracts and actual-ingestion Context parity with cold reload.
The complete import negative matrix, mobile and authenticated lease acceptance
remain part of the full release gates.

## Settings completion: lock and sync (working tree, 2026-10-01)

The November10 handoff refinement, released November11: active observations retain the local
working point and mark a newer remote point for explicit adoption; fresh entry
may adopt a clean server copy. Pending/conflicted points remain protected.
Coalescing never rebases onto a remote GET; an acknowledged predecessor is the
only automatic base-revision advance. Optional `ReadingSyncState.incoming` lives
in the existing settings store, with no database/package format change.
Details and validation limits: [reading tools](READING_TOOLS_CONTRACT.md#touch-boundaries-and-device-handoff--released-2026-11-11).

Reading positions use server revisions and account/operation-scoped receipts
(`20261001_0040`). The existing readingPositions store holds the local working
anchor; settings stores the server comparison and conflict marker. Only an
unsubmitted position may coalesce. Submitted outbox IDs and payloads remain
immutable through timeout/reload; at most five positions are sent per batch,
with ten-second request deadlines and at most five automatic attempts. A
response acknowledges only its own operation and preserves/rebases a newer
unsent position. Old unversioned local positions are queued for comparison;
client timestamps do not choose a winner.

Reader restoration freezes the initial saved anchor for that mounted source.
Remote progress refreshes do not scroll or replace the active window. Only
real user scroll or explicit destination intent creates progress; layout and
saved-position restoration do not. Restoration shares the real-DOM locator but
does not increment the persistence intent or cancel its own restore token.
Wheel/touch/key input still cancels restoration and records the new intent.
Explicit use-server choice goes through the existing real-DOM locator
and clears older captured idle/pagehide intent. Conflict choices recheck both
the displayed local anchor and server revision, including a strict online
refresh; unavailable or changed comparisons remain unresolved. Local storage
failures preserve the last durable position and expose retry. Online reading
can still restore freshly fetched server progress if local storage is unavailable.

Offline package replacement preserves pending/conflicted reading positions.
Their actual working anchors are included in scoped recovery ZIPs, fingerprints,
copy-removal review and the shared Offline & sync center. No Dexie/package
version change accompanies the server migration.

Account preferences use the existing Dexie settings store, with durable local
changes, per-field server base revisions, conflicts and the exact in-flight
operation identity. Migration `20261001_0039` adds server field revisions,
default Reader focus, default annotation position and account-scoped receipts.
Independent fields merge; a stale changed field requires keep-local or use-server.
Client timestamps never choose a winner. New edits during a response remain local
and rebase only after their predecessor is acknowledged. Responses older than
the cached field revision cannot roll that field back.

Preference requests have a ten-second deadline and exponential backoff capped at
five automatic attempts, persisted across reload. Window focus and reconnect do
not reset the limit; explicit Retry does. A lost response replays the same request
and operation ID. Authentication stops sync; invalid requests require intervention.
Layout changes from either local controls or incoming preferences use the Reader's
existing anchor capture/restore events. Default focus and annotation docking are
account values; floating window geometry remains device-local.

Legacy preferences migrate once only when the old authenticated account binding
matches the current UUID. Unowned values and another account's values are never
uploaded. Public authentication/Share pages do not initialize private preference
sync. Storage failures keep the current selection in memory, expose retry and
guard browser exit; deliberate logout/password change first persists that draft.
Pending preference fields and their values participate in signout review,
fingerprints and the explicit recovery ZIP. Removing a conversation copy excludes
account-wide preferences. No Dexie or offline package version changes are needed.

Expired authorization and an explicit server authentication rejection lock the
private Reader without deleting its account database, attachment cache or
outbox. The runtime closes the database, aborts pending IndexedDB transactions,
revokes attachment Object URLs, terminates the search worker and clears private
query results. Reads, exports, package writes and sync responses carry an access
generation: work begun for A cannot finish in B's namespace or after locking.
Only a server-verified session for the same account UUID removes that account's
persisted lock. Another account gets its own namespace. Explicit logout still
clears its protected local data after pending-edit review. The current account
panel offers sync, readable recovery export and explicit discard before logout
or password change. A SHA-256 snapshot fingerprint is checked again under the
sync Web Lock; changed drafts/operations abort the action. A short account-scoped
write freeze fences local writes and makes all tabs inert during the final
request. Request failure releases it and retains both stored and mounted edits.
The initiating UI navigates after cleanup, avoiding a competing expiry-event
redirect and a stale password-form beforeunload prompt.

Explicit logout no longer treats best-effort deletion as confirmed cleanup.
The exact account database/cache context is captured before locking. Failed or
blocked deletion retains a cleanup request in localStorage, with sessionStorage
and memory fallbacks. The private boundary is replaced by a cleanup recovery
screen; login can also resume persisted cleanup. A pending account cannot reopen
protected storage while its old deletion may still complete. A per-account
completion token makes other tabs' stale requests inert after a later login.
Cleanup removes only that account's database, assets, shell and stale identity
pointer, and preserves the legacy-owner binding. It waits up to three seconds
before offering retry; timeout does not mean success or cancel the IDB request.

When pending work cannot be inspected, ordinary logout retains the session.
The account panel offers an explicit destructive confirmation explaining that
local changes/preferences/drafts cannot be checked or exported. Only that
choice permits logout with unreadable storage. It still locks data immediately
and retains cleanup recovery; server request failure retains the session/data.
The temporary write freeze uses memory and BroadcastChannel when localStorage
is unavailable. If no browser persistence works, keep the recovery page open
until retry or clear this site's data in browser settings; no persistence across
closing that page is promised in that state.

Dexie stays at version 2, package writes at version 3, and package readers keep
versions 1/2/3. These changes introduce no migration. Local annotation/note
edits commit their row, search data and outbox operation in one transaction.
Queue timestamps are monotonic within the account transaction, including
multiple edits made in the same millisecond. Removal checks pending work inside
the removal transaction and refuses to delete without an explicit reviewed
snapshot. The center offers sync/export/discard for just the selected copy.
Deletion verifies that snapshot inside the write transaction, then atomically
removes its records, outbox, notebook drafts, conflict markers and merge drafts.
Download and sync locks coordinate removal with package/snapshot writers.
Other conversations and server data remain. Attachment-only cleanup requires
sync or export first and retains pending text edits and drafts.
Package replacement preserves pending notes and regenerates pending annotation
search entries rather than restoring the stale server search text.

Sync sends at most 50 operations per request and only the earliest operation
for each entity. Web Locks serialize tabs where supported; account-local
in-flight deduplication and server receipts also prevent duplicate application.
Receipts must correspond to the submitted operations. Snapshot reads happen
before local acknowledgment; a failed read retains the operation ID for an
idempotent retry. One local transaction acknowledges confirmed operations,
updates snapshots and preserves rows with newly queued edits. Failure counters
and bounded error categories persist; retry backs off with at most five
automatic attempts. Authentication failures suspend access, invalid operations
stop, and conflicts pause descendant edits. Conflict markers remain in the
existing settings store with the acknowledged local payload and action, so even
a deletion or an empty descendant queue retains the local intent for comparison.

PostgreSQL serializes online annotation/notebook writes, lazy notebook creation
and offline sync by subject, and locks receipt identities before first insert.
Concurrent retries apply once; competing base revisions preserve conflict
copies. A zero notebook base revision only bootstraps an untouched empty note,
never overwrites an already edited note.

Source-only follow-up (2026-10-15): the center inspects cached attachment
availability only on visible Copies, not Pending/Failures. Conflict/cleanup
replacement subviews pause the parent local-ledger subscription; returning
resubscribes. Global download/sync managers and visible copy verification are
unchanged. Already-started inspection helpers are not actively cancelled; the
existing active/sequence guards fence their late publication. The
[inspection report](../execution/ux-audit-sync-center-hidden-inspection-2026-10-15.md)
owns source evidence and unexecuted regressions, not a measured resource benefit.

The [scoped read-state follow-up](../execution/ux-audit-sync-center-read-states-2026-10-15.md)
(same date, source only) binds local read completion to tab/page/asset mode.
Unread/failed views do not report confirmed empty ledgers or reuse another
scope's rows/pagination. Matching successful data may remain visible with a
refreshing status. Entering another scope retires the prior completion marker
before shared ledger fields are republished. Finite storage/asset feedback is separate from action errors;
Retry only reopens the local subscription. A ledger failure invalidates earlier
asset-result publication. Independent preference status and existing download/
catalog controls remain. The partial-read follow-up below supersedes this
batch's aggregate-failure boundary. Regressions are authored, not executed;
no lock/browser acceptance follows.

The [tab-owned read follow-up](../execution/ux-audit-sync-center-tab-read-scope-2026-10-15.md)
(same date, source only) narrows the existing local subscription to the visible
owner: Copies reads copy rows/count plus download tasks; Pending reads outbox,
draft and conflict owners; Failures reads task/conflict/failed-operation
owners and bounded displayed-copy existence. The initial task entry retains
download reads even on Pending. Sorts, offsets, limits, read-state
guards, asset verification and mutations remain; hidden fields are neutral
placeholders, not displayed success. The inner-reader regressions are unexecuted.

The [partial-read follow-up](../execution/ux-audit-sync-center-partial-read-recovery-2026-10-15.md)
(same date, source only) settles the existing visible section reads separately.
Successful siblings publish after settlement even if another read failed.
Failed section names belong to the current tab/page/mode marker and are shown
explicitly; their stale in-memory rows are not represented as current, and
their missing counts do not establish an empty view or clamp a shared page.
Copies paging depends on its own count; Pending paging depends on operations
and drafts; Failures paging depends on tasks, conflicts and failed operations.
Initial-task lookup cannot resolve a failed task read as “no matching record”.
Copies-only asset verification retains its specific error and late-result fence.
Local Retry remains read-only. Cleanup still waits for known download status;
combined pending export waits for its required reads. No stored data, Dexie/
package version, API, download, synchronization or mutation change. Shared
regressions are updated but unexecuted; real storage/browser acceptance remains
pending.

The [visible-inspection coalescing follow-up](../execution/ux-audit-sync-center-inspection-coalescing-2026-10-15.md)
(same date, source only) bounds Copies scans within one effect to one active
page and one replaceable latest pending page. Every started sibling settles
before the next page starts, including when one rejected. New emissions replace
queued work; ledger/copy read failures, navigation exits and cleanup retire it.
Existing verifiers, page row bounds/order, asset mode and late-result guards
remain; no verification result is reused. Already-started work cannot be
actively cancelled, and retired/current effects may overlap while it settles.
No extra subscription, timer, cache policy, stored byte or manager change.
Shared regression cases are unexecuted and no CPU/RSS improvement is measured.

The settings menu and Library menu open the same Offline & sync center. It has
offline copies, pending edits, and failures/conflicts views, with paged rows,
asset completeness, manual sync retry, source links, download cancellation and
retry, explicit attachment-cache cleanup and copy removal. The center compares
current canonical and local content and offers keep-local, keep-server and manual
merge. Merge drafts persist in account-local settings; edits to Markdown blocks,
titles and comments preserve reference blocks. Resolution checks both canonical
and conflict-copy revisions under the same PostgreSQL subject lock. Changed
versions require a fresh comparison; confirmed resolution removes the temporary
copy and updates annotation search and notebook references.

Source-only [merge-draft follow-up](../execution/ux-audit-offline-conflict-merge-draft-refresh-2026-10-15.md)
(2026-10-15): the manual annotation/notebook merge initializes from the stored
draft or local content once per conflict visit. `Compare again` refreshes the
versions without replacing that merge, including failed/pending saves and
newer in-memory edits. Explicit local/server-as-draft choices still replace it
through the same save path. Failed saves retain dirty/exit protection and
`Retry saving draft` writes the retained merge. Locale changes translate
feedback without another comparison read/focus reset. A real conflict-key
change resets visit state and retires old read/save completions; existing
writes are not cancelled. Draft keys/storage, resolution receipts, descendant
rebase and conflict policy are unchanged. New controlled-component regressions
are unexecuted, not covered by the older runtime evidence below.

The separate [resolution recovery follow-up](../execution/ux-audit-offline-conflict-resolution-recovery-2026-10-15.md)
(same date, source only) contains a failed marker lookup during error recovery
instead of letting that second failure reject the discarded action promise.
Unread/failed marker state is explicitly unconfirmed: neither fresh choices
nor request retry is offered until a successful read. `Recheck resolution
status` reads the marker and, if no non-STALE request exists, the comparison;
it never prepares, submits or acknowledges a resolution. Merge memory, dirty
protection and finite localized feedback remain. Generation checks fence
already-waiting confirmation/prepare/retry/recovery/invalidation continuations
and old return callbacks after key change/unmount. A write/request already
started may finish; its stored request and server receipt rules below remain
authoritative. No cancellation, cross-tab reconciliation or new queue is added.
The shared regression remains unexecuted and adds no runtime acceptance.

A resolution request and the specific descendant operation IDs included in its
comparison are persisted before sending. Retry reuses that operation ID through
the existing server receipt table, including after the copy was already removed.
Only an acknowledged resolution removes its marker and superseded outbox items.
New edits queued during its snapshot fetch remain; only fields changed by those
edits are rebased onto the selected resolution. Failed snapshot/storage work
retains the request for retry. A conflict marker counts as pending work even
without descendant outbox records and prevents copy removal/cache cleanup. Package
replacement also preserves its canonical working row and conflict copy while a
resolution is awaiting acknowledgment, even if the new server package already
contains the resolved version.

Notebook inputs wait for the initial record and account-local draft. Drafts
persist on input in the existing settings table with a tab identity and a
compare-and-set version. Their original notebook base revision is retained on
reload. Failed saves preserve the draft and offer current-version comparison,
keep-current or explicit application against that compared version. Draft links
in the center can reopen another tab's draft; no second notebook is created.
The former append-copy conflict action is replaced by the center's resolver.
Expanded/mobile/desktop notebook views use the same editor. Input not yet safely
stored guards closing and browser navigation.

`chat-reader-unsynced-changes.zip` contains `changes.json` and readable `notes.md`.
It includes scoped pending operations/deletions, annotations, notebooks, notebook
drafts and conflict merge drafts. Export never acknowledges work or clears data.
This is an explicit recovery export, not a `.cr` archive or an automatic restore
format; the UI explains copying text back and the exclusion of attachment bytes.
No authentication credentials or session values are included. Export is limited
to 256 MiB of encoded source data. Changes made after export invalidate the
reviewed fingerprint before destructive cleanup.

Download requests persist in the account's existing Dexie settings store before
HTTP admission. Their stable idempotency keys, scope, asset tier, base revisions,
server job/package IDs, cancellation and current phase survive refresh. The
global download manager resumes one writer per account using Web Locks where
available, while the existing API worker remains single-concurrency. Closing a
settings panel does not cancel the underlying work. Network interruption keeps
a resumable record; failures expose explicit retry. A lost admission response
replays the same key and request; PostgreSQL serializes admission and rejects a
changed request with 409. Terminal server jobs also retain their identity on
replay. Rebuilding a cancelled/failed generation uses a new key deliberately.

Usable base revisions now require known attachment metadata and complete cached
bytes for the requested asset tier. Same-version packages therefore still fetch
missing files or a higher tier. Each imported conversation records its last
asset tier; package v3 carries an additive `downloadable` flag derived from
server asset/scan policy. Older packages without it remain readable. Cache
presence alone cannot override an explicit non-downloadable flag. Switching to
a lower tier retains existing files; only explicit cleanup releases them.
Cancellation aborts the package transaction and rolls back staged cache writes;
a package already committed remains committed. Removal/attachment cleanup reject
unreviewed pending edits and active downloads, and share browser writer/sync locks.

Evidence: `settings-offline-conflicts.spec.ts`, `test_annotation_conflict_resolution.py`,
`settings-offline-center.spec.ts`, `test_offline_download_postgres.py`,
`settings-offline-lock.spec.ts`, `settings-offline-sync.spec.ts`,
`auth-recovery.spec.ts`, `test_annotation_sync_postgres.py` and existing
annotation API tests. Subsequent draft/cleanup/signout integration passes nineteen
real browser cases plus three real authentication/Share cases, thirteen
authentication-recovery contracts and fifteen annotation API tests. All use
synthetic data. Preferences have dedicated two-device, reload/retry and Reader
anchor tests in `settings-preferences.spec.ts`. Nine real reading sync cases
cover both conflict choices, incoming remote progress without scrolling,
lost receipts, newer edits, quota failure/retry, stale/unavailable comparisons,
package replacement, unavailable initial IndexedDB/reopen and scoped export/removal.
The latest integrated gate passes 42 real settings browser cases and 13 auth
fault contracts, with four cleanup failure cases and three additional real
authentication/Share cases. Subsequent complete PWA, negative and long-Reader
runs and the compiled-worker cold-start correction are tracked in the dated
settings execution record; counts from overlapping runs must not be added.
Older sections describe the existing baseline.

Last verified: 2026-08-15

## Scope and Existing Versions

Release E closes browser-side negative paths without replacing the PWA,
changing server artifact publication, or changing user data formats.

| Boundary | Current code contract |
| --- | --- |
| Service Worker scope | `/library` only |
| Shell storage | Cache Storage revision caches plus one active metadata record |
| Offline records | Dexie schema version 2; version 1 stores remain readable |
| Offline package | Writes version 3; reads versions 1, 2, and 3 |
| Attachment bytes | `chat-reader-offline-assets-v1` Cache Storage |
| Release E migrations | No Dexie or Alembic migration |

The package and Dexie versions above predate Release E. Release E does not
downgrade them to the older planning assumptions.

## Storage Ownership

```text
Cache Storage
  chat-reader-library-meta-v1
    /__chat_reader_library_active__ -> active shell record
  chat-reader-library-shell-<revision>
    shell HTML, critical runtime resources, optional resources
  chat-reader-offline-assets-v1
    versioned attachment originals

IndexedDB / Dexie
  chat-reader-offline-library
    conversations, messages, blocks, search, annotations, positions,
    package metadata, attachment metadata, and outbox
```

The active Service Worker and its active-record cache entry are the shell
source of truth. Dexie package metadata is the conversation-package source of
truth. A cache hit alone never promotes incomplete or corrupt data to READY.

## Shell State Machine

Before Release E, a cached `/library` navigation could be returned even when a
critical JavaScript or stylesheet entry was missing. With the HTTP cache also
empty, Next.js could show a generic client exception.

After Release E:

```text
no active record
  -> CHECKING -> first preparation -> READY or UNAVAILABLE

active A complete
  -> READY immediately
  -> background prepare B
       success -> activate B -> cleanup A
       failure -> A remains active -> READY + non-blocking update failure

active record with critical resource missing + offline navigation
  -> standalone OFFLINE_INCOMPLETE response
  -> explicit reconnect/retry action

optional resource missing
  -> shell remains READY
  -> only that feature/update reports unavailable
  -> online reconciliation repairs the missing resource even at the same revision
```

The standalone incomplete response has no external script, style, font, API,
or image dependency. It cannot enter a reload loop.

## Critical and Optional Resources

Library searches rerun after the local search index finishes loading or
refreshing. A query entered during cold start cannot remain an empty result
from an uninitialized index; superseded queries cannot replace current results.
The search worker reports its compiled entry and imported resources after it
starts. These actual JavaScript assets are critical shell resources; a separate
URL expression for the TypeScript source is not a usable worker manifest.
Webpack worker entries use `/library/_next/static/`, rewritten by Next to the
same `/_next/static/` build assets. A dedicated worker is its own client, so its
entry must stay inside the existing `/library` service-worker scope for offline
startup. Imported static chunks remain on the same origin and in the shell
allowlist. No wider service-worker scope or blob/eval CSP exception is added.

Worker errors, message errors and ten-second request deadlines reject pending
search work and expose a retry action instead of an empty-results success.
Retry rebuilds from the retained local documents; search failure does not block
conversation selection or remove offline copies. Expiry still terminates the
worker and invalidates outstanding access generations. The cold-start browser
gate clears the ordinary HTTP cache while preserving Cache Storage, disconnects
the network, and verifies actual search results in a new page.

### Search readiness follow-up — 2026-10-15, source only

The shared bridge now binds index readiness to one Worker/init promise and
offline access generation. A nonblank query waits for an initialization already
in progress; without one, or after reset/replacement, it rejects as unavailable
instead of creating a fresh empty index. A blank query and an initialized empty
corpus remain legitimate empty results. Runtime resource inventory can create a
Worker without marking its index initialized. No second corpus is retained.

Offline Reader's explicit search Retry prepares the query through Library's
existing queued/coalesced local rebuild, on both mobile and desktop surfaces.
The preparation is scoped and consumed once, not run on ordinary typing or
automatic query retries. Access checks span preparation and the search response.
That local search query uses `networkMode: "always"`; remote search retains its
inherited network policy. No global QueryProvider setting or other Reader query
policy is changed by this follow-up.

The [readiness report](../execution/ux-audit-offline-search-readiness-2026-10-15.md)
owns the source evidence and retained continuation outputs. Its two focused
regression files pass 19/19, with targeted Web ESLint and nonincremental
typecheck also passing. No browser, service, real Worker/IndexedDB, build, CI,
deployment or CPU/RSS acceptance ran for it. Earlier cold-start browser
evidence does not accept this new recovery branch.

### Reader query scheduling follow-up — 2026-10-15, source only

Offline Reader metadata, saved-position and initial complete-turn queries,
dialogue/section sheet prefetches and both navigation component queries use
`networkMode: "always"` when the data source is offline. They must not wait for
Query's online manager before executing IndexedDB reads. Desktop and sheet
placements pass the same explicit policy. A custom loader or source-key prefix
alone never implies offline scheduling.

Remote Reader and Share callers retain inherited policies: when no explicit
mode is provided, the property is omitted rather than set to undefined, so
provider/key defaults are not overwritten. Global QueryProvider is unchanged.
Keys, enabled expressions, stale times, placeholders, explicit retry settings,
complete-turn/anchor loading and saved-position freezing are unchanged. Local
`always` queries adopt Query's default of no network-reconnect refetch; explicit
invalidation remains available. Local utility subpanel query owners are outside
this scoped repair.

The [query-policy report](../execution/ux-audit-offline-reader-query-policy-2026-10-15.md)
owns pre-edit evidence and authored, unexecuted regressions. No tests/gates,
services, browser, build, CI, deployment or CPU/RSS acceptance ran for this batch.
Package versions, Dexie schema and user data are unchanged.

Cached `/library` HTML hydrates with a stable initial shell snapshot, selection
and connectivity state; the requested conversation and live network status are
applied after hydration. This avoids replacing the cached tree during a cold
offline navigation with query parameters.

Critical resources are current document scripts/styles, Library navigation,
the offline search worker, icons, bundled KaTeX assets, and warmed Viewer
runtime chunks required by the active shell. The cached built-in Acquisition
Skill ZIP is optional. A missing optional Skill does not make Library or Reader
unavailable.

The inventory comes from the current document and explicit runtime warming. It
does not use arbitrary historical Performance entries or API responses.

## Conversation Package Invariant

```text
FAILED UPDATE MUST NOT DESTROY LAST KNOWN GOOD OFFLINE STATE
```

The client writes attachment bytes to an immutable internal cache key based on
server-controlled attachment identity and SHA-256. It then commits Dexie
metadata in one transaction. Only after that commit may old cache keys be
best-effort deleted.

```text
new versioned attachment cache entries
  -> validate declared byte size
  -> Dexie transaction commits package/current records
  -> old attachment cache entries become cleanup candidates
```

Legacy attachment keys containing only the attachment ID remain readable. New
writes use `attachment id + SHA-256`; this avoids overwriting the old bytes
before the new Dexie state commits. Cleanup failure is local cache debt, not a
failed committed update.

## Attachment and Viewer Misses

Every offline attachment read checks Cache Storage bytes against the current
metadata size. A missing or truncated entry is removed from the usable set and
resolves to `offline_unavailable`. SHA-256 metadata remains part of the
content-addressed cache identity, but reads do not re-hash file bytes.

| Condition | Result |
| --- | --- |
| Cached original valid | Viewer/download may use a short-lived Object URL |
| Metadata exists, bytes absent | File row says unavailable offline |
| Bytes disappear after file-list query | Viewer shows explicit unavailable state and Retry |
| Cached PDF/image/text bytes absent | No blank stage or permanent spinner |
| Viewer closes on error | Existing Esc/X/backdrop and focus restoration apply |

Offline misses never enumerate server files, create derivatives, widen access,
or start jobs.

Source-only query follow-up (2026-10-15): the offline conversation file-list
query uses `networkMode: "always"`; inline attachment, Viewer shell and Viewer
item queries add that policy only for `access.kind === "offline"`. Cached
metadata/byte reads therefore do not wait for Query's connectivity gate.
Owner/Share/admin paths omit the override and retain inherited defaults and
access arguments. Existing enablement/lazy gates, stale/GC times, verified-cache
checks, access-generation fencing and Object URL release effects are unchanged.
Local `always` queries use Query's normal reconnect default; explicit Retry and
invalidation remain available. This does not guarantee bytes or viewer runtime
resources are cached. The [attachment scheduling report](../execution/ux-audit-offline-attachment-query-policy-2026-10-15.md)
owns authored, unexecuted regressions and the source-only acceptance boundary.

## Quota, Interruption, and Restart

Quota failure is the write exception, not `navigator.storage.estimate()`. An
estimate may improve messaging but cannot prove a future write will succeed.

| Failure | Previous committed state | Partial new state | User state | Retry |
| --- | --- | --- | --- | --- |
| Shell cache quota | Active shell A remains | Failed staging cache removed | A usable; update failed | Explicit retry |
| Package cache quota | Package A and old bytes remain | New immutable entries may be removed/orphaned | Update failed; A usable | Idempotent |
| Dexie transaction abort | Package A remains canonical | New cache entries rolled back/bounded | No false READY | Idempotent |
| Truncated package | Package A remains canonical | No committed B | Explicit failure | Allowed |
| Browser/SW restart during failed B | Persisted A reloads | Incomplete B ignored | A usable offline | Allowed |
| Corrupt cached bytes | Metadata remains; bytes rejected | Bad cache entry removed | Explicit unavailable | Reconnect/update |

Automatic shell registration/reconciliation is bounded by the existing single
preparation/reconciliation promises and one navigation retry. Conversation
package retry is user-owned through the existing Update action. Repeating a
retry with the same package identity does not create duplicate current rows.

A same-revision no-work result requires an empty missing-resource set, not just
critical-resource readiness. Same-revision preparation fetches only missing
allowlisted entries in the existing active cache; it does not replace intact
bytes, metadata or other accounts' caches. Failed repair preserves the usable
shell. A different revision still uses the existing staged replacement path.
The client normalizes same-origin allowlisted resource URLs before deduplicating
and sorting its revision inventory. Discovering an absolute DOM URL again as a
relative runtime path or with a fragment does not change the shell revision.
Distinct query strings remain distinct resources; origin/path restrictions are
unchanged. This keeps same-version repair from becoming an unnecessary staged
replacement when only resource-discovery timing changes.
The scoped implementation has synthetic checks and awaits its negative browser
gate; see the [follow-on audit](../execution/ux-audit-post-release-recovery-2026-10-08.md).

## Reconnect

Shell availability and conversation-package availability remain separate.
Valid states include `shell=READY, conversation=NOT_CACHED` and
`shell=READY, conversation=STALE`.

Offline-to-online transition may reconcile the shell or discover a package
update, but it never deletes the current package before the replacement is
fully persisted. Connectivity checks do not advance the canonical
Conversation revision. Network flapping must not create unbounded polling,
reload, logging, or package jobs.

## Test Contract

`e2e/pwa-negative.spec.ts` runs only in a dedicated test-instrumented
production build. The normal production bundle does not expose its package
fault bridge. The suite uses real Cache Storage, Service Worker, IndexedDB,
offline network state, Chromium quota override, and an isolated persistent
browser profile.

Release builds execute:

```text
normal quality and default PWA matrix
  -> test-instrumented production build
  -> Release E negative matrix with no scoped skips
  -> build deployable images from a fresh checkout/runner
```

The matrix covers runtime chunk/critical/optional misses, online recovery,
shell quota, package quota after a partial write, Dexie abort, attachment and
Viewer misses, corruption, truncation, browser/SW restart, package identity,
idempotent retry, reconnect, and bounded offline/online transition.

## Security and Privacy

- Fault injection is compile-time test-only; there is no public query switch.
- Tests use isolated synthetic browser profiles and synthetic conversation data.
- Logs and reports do not include message content, filenames from user data,
  tokens, signed URLs, cookies, or secrets.
- Share remains online-only under its existing contract.
- Cache recovery does not clear all site data or delete committed packages.
- AssetObject GC, automatic server cleanup, package format changes, and new
  synchronization engines remain out of scope.
