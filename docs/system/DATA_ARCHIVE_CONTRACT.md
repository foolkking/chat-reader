# Data archive contract

<a id="archive-access"></a>
## 附件随包交付

个人 v1 和系统 v6 `.cr` 继续保留迁移范围内的附件记录与历史引用。只有可用、已解析、扫描通过或部署明确允许的引用，才能带出同样符合条件且未删除的对象。已分离或已删除的历史条目还须存在归属这条对话的版本引用。拦截项不随其他同哈希引用重新关联，缺失的原件在清单中标明。正文点击下载的授权不因迁移规则而扩大。

带附件的 Markdown 和 CanJSON、Context、离线包、个人与系统归档及单独打包的附件在 ZIP 校验后、提交领取记录前检查原件与引用。打包期间失去权限时任务失败，未提交的文件随事务回收。已在生成前不可用的原件按各格式的缺失规则处理。普通带附件包允许同一引用在生成期间合法更换对象，交付仍取一致快照，原对象也必须可用。下载后的本地文件无法远程收回。

迁移和离线写入器仅临时记录引用、对话和对象三个标识，每条 48 字节，超过 64 KiB 转入同目录的临时文件。每批最多核对 200 条，发布事务完成前保留相应行锁。详见[跨入口与并发测试](../execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-roundtrip)。

## Conversation integrity and reading position — local candidate, 2026-12-08

At the 2026-12-08 checkpoint, single-conversation archives wrote
`chat-reader-archive` v3 and read v1/v2/v3; the API option `cr_v2` retained its
historical name. That format was superseded by the breaking `.cr` contract
below on 2026-12-18. The old integrity description remains historical evidence;
current `.cr` acceptance is defined only by the personal v1 and system v6
contract below.

Export reading positions are scoped to the requesting subject. Restore assigns
the importing owner and remaps message/version/block locator UUIDs into the new
conversation while retaining offsets and literal reading labels. Optional
description, annotations and notebook exports remain opt-in; description was
not lost by the existing exporter. The initial contrary inference is retained
and corrected in the [audit and restore evidence](../evidence/table-archive-offline-2026-12-08/README.md).

## 项目对话导出（v0.1.7 已上线，非项目备份）

- 在项目或跨项目的对话列表中，**导出所选 N 条**使用明确勾选的稳定 ID，按选定顺序写包。排序、分页、加载更多不会缩小或扩大旧选择。项目内区分两种变化：仅移出本项目且仍可访问时，可明确保留原清单或仅导出仍在项目的部分；已删除或不再可访问时，不提供原清单，不返回该条标题，保留仍可用的勾选供再次确认。若全部不可用则不建任务。通用跨项目入口始终重新检查每个来源的所属权。
- **项目 `⋯ → 导出项目对话…`** 查询该项目的全部活动对话，按本项目排序。只处理一个项目；归档项目与归档对话是不同状态。核对成员身份与顺序，数量相同也可能需复核；只在变更时显示少量仍可访问的标题。超出当前条数门槛时须分批，不发布截断包。已受理的任务不会因后续移入其他对话而扩大。
- `GET /api/projects/{id}/export-preview`、`POST /api/conversations/batch-export`（可选 `project_scope`）、`GET /api/conversations/batch-export/requests/{uuid}` 复用既有任务与所有权校验。请求异常后可**核对上次导出**；同一浏览器标签刷新后可找回该账号的短期收据。核对是只读操作；受理不等于生成完成。
- ZIP 每条对话一个带编号的 CanJSON 数据文件。可以包含来源标识、正文及附件名称，但不含附件原件、批注、笔记或项目结构。可解压单条再导入；不要把整个 ZIP 当成可一键恢复或已脱敏的备份。任务冻结的是**对话 ID 清单**；正文读取的是 worker 的一致快照，不承诺是点击那一刻的字节。
- 重建过期的批量制品使用原选 ID 和当前可读内容，**不是重导当前整个项目**。需要新的成员清单时重新进入项目导出。可恢复的数据迁移仍走个人归档；接续上下文使用单对话 `.context.zip`。本功能不从 ChatGPT 枚举项目，也不向任何对话追加消息。

## Current additive extension — implemented 2026-11-05, deployed 2026-11-06

Released in exact `67e6336` after complete CI `42043078359`; see the
[release receipt](../execution/RECOVERY_CONSISTENCY_RELEASE_2026-11-06.md).

At that release, optional `user_features_version:1` added collections and
reading baselines to personal v1/system v5 archives without changing their
format numbers. Older archives were accepted by that release. The current
breaking `.cr` formats and compatibility rules are specified below.
Ownership/reference validation, remapping and deduplication are described in
the [current contract](COMPREHENSIVE_OPTIMIZATION_CONTRACT.md).
Browser drafts, local permission, sessions/credentials and Share links are excluded.
The dated no-portability limitations below are superseded for these declared tables.
Current personal preview also reports per-collection current/incoming/limit and
`can_restore`. Overflow preserves the upload, blocks confirmation and is rechecked
under collection locks before worker asset work. Refresh after managing existing
collections; no data is silently skipped. Full behavior:
[recovery consistency](COMPREHENSIVE_OPTIMIZATION_CONTRACT.md#recovery-consistency-follow-up).

Archive baseline is included in the release referenced by `PROJECT_STATE.md`.
The recovery paragraphs below retain their local-work checkpoint of 2026-10-07;
their former unreleased labels do not override the current release above.

## Task status and interrupted refresh (local, 2026-10-07)

Personal/system panels reconcile list and selected-task snapshots using server
queue time first, then execution activity and phase. A retry's new queue time
outranks the previous failed run. Current failure/cancellation cannot be hidden
by an older active list entry. Equal execution snapshots use the newest received
read for dynamic artifact fields; server admission remains authoritative.

Preflight task detail reads, like archive history, report current temporary-file
availability and expiry through the existing archive artifact service. Owner
checks precede these reads; no physical storage paths are returned. Download
lifetimes and restore-upload admission remain unchanged.

Acknowledged cancel/retry responses update the selected task immediately.
Subsequent query refreshes do not hold the action's busy state. Archive metadata
and action requests have a 20-second bound, while file upload retains independent
progress/cancellation. Unknown writes keep the existing task/key; no automatic
resubmission is added. Detail refresh failures offer a read-only retry. Empty
records are shown only after a successful online read. Restore completion can
invalidate Reader/library state from task details even if history is unavailable.
Evidence and unrun gates: [recovery audit](../execution/ux-audit-archive-recovery-2026-10-07.md).

## Invalid upload and expired preview recovery (local, 2026-10-07)

Personal/system preflight failures with known malformed, incompatible or invalid
archive input offer **Choose another archive**. Missing, changed or expired uploads
offer **Upload archive again**. Unknown or runtime failures retain **Retry task**;
export-generation failures are not classified as bad restore inputs. The same
frontend classifier drives panels and Task Center; backend retry admission is
unchanged and remains authoritative.

Replacement returns to the matching upload form, clears the old file selection
and upload idempotency key, and focuses the file input. Personal preference import
returns to unchecked. Opening that form does not create a task, delete the old
upload or modify canonical data. New files still pass real worker preflight before
restore; offline/busy states disable replacement.

Task Center exposes archive details for failed/cancelled records and suppresses
generic retry only for known input failures. Delivery links remain limited to
committed results. Cancellation has a detail entry, not a new dedicated replacement
flow. No archive format, ownership, empty-instance or API/schema change is introduced.
Evidence: [replacement audit](../execution/ux-audit-archive-replacement-2026-10-07.md).

## Container and scope

2026-10-05 local Skill selection follow-up: configuration preflight permits a
legacy locale slot to reference a Skill originally uploaded under another locale.
Account ownership, category and existence checks remain mandatory. Explicit new
choices fill both compatibility slots; archives preserve divergent legacy choices
until the user unifies them. PostgreSQL personal/system roundtrip coverage includes
these preferences and immutable Bundle history. Archive versions are unchanged.

`.cr` uses a format discriminator in `manifest.json`; its version is unrelated
to the offline `.crpkg` version. Offline package v1/v2/v3 and Dexie v2 are
unchanged. The earlier single-conversation `.cr` read/write contract below is
superseded; do not infer it remains accepted from the historical checkpoint
sections above.

<a id="current-cr"></a>
### Current `.cr` contract

Personal `.cr` is `chat-reader-personal-archive` v1; system `.cr` is
`chat-reader-system-archive` v6 with the current declared configuration,
Skill-bundle, Context-file, support-request and personal-feature extensions.
Only system v6 is accepted. Legacy single-conversation `.cr` and old system
archive versions are rejected rather than interpreted as the new contract.
Offline `.crpkg` v1/v2/v3 and browser Dexie v2 are unchanged.

System v6 retains account-owned canonical data, empty projects, message
history, deleted/detached attachment identities and available object bytes.
Tombstoned annotations remain available for conflict references. Derived
search/heading/render data is rebuilt from canonical content.

System archive uploads merge into a populated instance through the
asynchronous upload → full preflight → explicit account mapping → confirmation
flow. The old synchronous `/api/system/archive/restore` endpoint is removed.
Root maps to the current Root Admin; each ordinary source account must be
explicitly mapped to an existing account or a new account. Email is only a
suggestion and never grants automatic identity merging. New accounts retain
portable source data but have no source password and must set one through the
existing reset flow. The restore transaction stores a reset-only marker for a
new principal. A login attempt still runs the usual Argon2id verification
against the missing-account example and always fails, even on a match. A
successful one-use reset replaces the marker with the new password hash.
Approval, disabled state and verification requirements remain effective.

The system restore worker can populate an inactive account's preferences,
reading list and manual project order within the mapped account transaction.
The account must still exist. Importing its data does not activate it or
allow ordinary writes. Personal restores keep the active-account check.
The authenticated regression covers both `PENDING` and `DISABLED` accounts
in `tests/test_system_archive_tasks.py`.

Project/conversation owners and Reader subject keys are remapped together.
Imported projects remain distinct; duplicate names receive a restored suffix.
Target settings win by default. The administrator can separately merge
non-conflicting system Skills and adopt the displayed feature-policy changes.
A policy revision mismatch aborts the transaction. Only newly created accounts
can receive archived quota overrides, and only when adopting feature settings.
Existing account overrides, sign-in policy and credentials remain unchanged. Canonical rows, configuration, assets and the restore
receipt commit or roll back together.

In account storage mode, personal preview returns `storage_capacity` for a
finite limit. The snapshot contains `used_bytes`, `added_bytes`, `limit_bytes`
and `shortage_bytes`. It reserves no space. The worker rechecks the destination
under the account lock before publishing objects and settles the actual change
at commit. An already restored archive adds zero. Freeing space or changing the
limit allows retry from the retained source while it is still available.

The administrator restore endpoints check all mapped destinations before the
first account publishes files. An adopted feature policy and new-account
overrides are staged inside the restore transaction first. Attachment reuse
reduces the charge only for an account that already references the object.
The upload capabilities field `maximum_upload_bytes` returns `0` when the
product limit is disabled. A missing capabilities response is a read failure.

The separate administrator action `POST /api/admin/backups/{backup_id}/restore`
uses a ready server artifact and the authenticated administrator's destination
policy after recording the audit attempt. The isolated restore benchmark uses
the destination root administrator's policy. Both honor explicit per-item
limits in that mode and avoid falling back to environment ZIP limits when the
administrator has selected account storage quotas. They do not bypass owner
mapping requirements for ordinary accounts.

Personal and system merges share a PostgreSQL transaction lock for publishing
archive objects. System merges take it before locking the data tables. The
number of publication locks stays constant as the attachment count increases.
Object lookups lock at most 200 candidate identities per query. Each published
object still requires bytes, digest and scanner checks. Rollback cleans up new
objects and preserves previously stored bytes. The current version of each
message is validated against its owner during preflight and remapped at insert.
Each restore or upload finalization batch probes for a missing native MIME
library once. File signatures and scanner decisions remain per object.

An existing mapped account's current display/reading/sorting preferences are
not overwritten during restore. The user receives a persistent in-app choice
to apply the archived preference set or keep current settings; neither choice
is made on the user's behalf. The pending choice is durable and scoped to that
account and archive digest; adopt/keep are idempotent, and an opposite second
choice is rejected. New accounts receive their portable preferences during
restore. User formats, rules, Skills and collections follow the additive merge
contract: equivalent content is reused and existing selections remain; target
global publication/policy is not changed.

No archive identity contains password hashes, deployment digests, sessions,
verification/reset grants or usable sharing credentials. A `.cr` is a
user/system migration archive, **not** the server disaster-recovery backup.
System v6 requires `configuration_version: 1` and the current declared
extensions; unknown extension versions, missing declared members and
undeclared files are rejected. Preflight validates types, checksums, references,
source accounts, alias cycles, selected-version relationships, Skill ownership/
category and policy constraints. Two source accounts cannot silently map to one
existing account. Target preference revisions advance through the existing
preference service, not source counters. Credentials/environment values never
come from an archive.

## Integrity and transaction boundaries

Export queries use SQL subqueries and batches of 250, avoiding an unbounded
list of message/version IDs in PostgreSQL bind parameters. PostgreSQL export
reads use a separate read-only repeatable-read snapshot while the worker
retains its existing progress/commit session. Concurrent changes therefore
cannot splice two snapshots into one archive. Attachment bytes are streamed
and checked against both stored size and SHA-256 before publication.
Both exporters run the complete corresponding archive preflight before publishing.

Exports enforce the same configured upload, expanded-size, JSONL/manifest,
member-count, object-count and per-object limits as restore. Highly repetitive
entries are streamed into a second staging ZIP with those entries stored
uncompressed; their canonical bytes and checksums do not change. If the result
exceeds the upload limit, the job fails before publication with a capacity
error. Cancellation or failure removes both staging files. Administrators must
review `BUNDLE_MAX_*` and `CANJSON_MAX_LINE_BYTES` consistently with upload/proxy
limits before retrying; no attachment is silently omitted to satisfy a limit.

Restore rejects duplicate/unsafe member paths, links/encrypted entries,
oversized expansion/lines, invalid/duplicate-key JSON, missing tables,
incorrect record counts, checksums and object sizes. All declared canonical
entries and included assets are validated before writes. JSONL restore reads
are repeatable bounded iterators and flush in batches without intermediate
commits. Current system v6 restore is additive; an empty-instance prerequisite
does not apply.

Archive-created physical objects are tied to the SQLAlchemy transaction.
Rollback, commit failure and session close remove those objects; nested
rollback cleans only its own objects, while nested commit transfers ownership
to the parent transaction. Existing objects are not registered for deletion.
Interrupted asset staging and export cancellation clean their `.part` files.
Final export artifacts use the worker publication contract and the Root-controlled
download lifetime (default three minutes), with explicit-close release, protected
active transfers and regeneration. Restore uploads below retain their separate
24-hour admission lifetime, measured from the original upload and not extended by
retry. An accepted restore protects the input while queued or running. Successful
restore and explicit discard durably request immediate deletion after the database
transaction commits; failed unlink remains tracked for bounded retry. An upload
that remains failed or abandoned without explicit discard is reclaimed after its
24-hour deadline. These private inputs are operational staging, not disaster-
recovery data and are excluded from server data backups.

## Personal backup and additive restore

The `create_personal_archive` service writes
`chat-reader-personal-archive`, version **1**, with `restore_mode=additive`.
Its queries include only the requested active account's projects,
conversations/history/assets, Reader state, preferences, held format/rule
revisions and aliases, personal exceptions/preferences, Skills and selections.
System publication is not exported; unheld newer revisions and the original
author's private identity/name/verification samples are excluded. Include-
archived filtering applies to the owned canonical graph. Shared declarations
remain references to their version identities rather than duplicate libraries.

Personal settings expose separate backup and restore actions. Root's personal
panel has the same owner boundary; instance-wide backups remain in admin
settings. Missing attachment files remain explicit in export, preview and
restore, including a second export after restore; an absent AssetObject cannot
produce a false complete archive.

`/api/me/archive/exports` creates a normal single-worker export job. Uploading
to `/api/me/archive/previews` streams to managed export storage and creates a
preflight job; the API thread does not parse the ZIP. Uploads have server-chosen
names, no download endpoint, and an ExportArtifact reference protecting the
source from manual orphan cleanup. Uploads expire for new restore admission
after 24 hours; an already-confirmed restore retains its source until it ends.
Explicit source removal is serialized against confirmation and running restore,
deletes no canonical data, and releases the artifact reference. A failed unlink
leaves a managed orphan for the existing manual cleanup process.

Preflight validates the entire graph, supported fields/configuration, table
checksums/counts, internal references, alias cycles and included attachment
bytes. It returns counts and up to 50 project/conversation titles; this limit
affects only the preview list. The digest uses canonical declarations rather
than ZIP order, timestamp or compression. Confirmation sends the preview task
ID, digest and separate `include_preferences` boolean, default false. Execution
validates the upload bytes and archive again before writing.

Migration `20261001_0041` adds `archive_restore_receipts`, keyed by account UUID
and content digest independently of task retention. PostgreSQL locks serialize
duplicate confirmations/restores. Imported data, configuration, optional
preference updates, file ownership and the receipt commit with final job status
in one transaction. Cancellation winning the final publish comparison rolls
back the import. Repeating an already-restored archive identifies the prior
restore and does not reapply preferences. A changed preference choice sets
`restore_options_not_applied` in the task result.

Restore creates distinct projects/conversations and remaps messages, versions,
attachments/URIs, notebook annotation references, reading anchors and conflict
links. Name collisions get a restored suffix. Search and TOC data are rebuilt.
Held formats/rules reuse equivalent configuration after recomputing its digest,
including legacy revisions whose stored digest is absent. New formats are
personally usable, but archived verification claims do not authorize system
promotion. Skills retain their existing content/selection model; paused
stage-five version editing is not implemented. Missing attachment bytes cannot
establish possession of another user's object.

Settings and Task Center reopen the same durable task. Both personal and system
preview retries with the original key must match the upload length and SHA-256.
The task retains these two values after file cleanup. Different bytes or an
unverifiable legacy upload return 409 and require a fresh preview.
Retryable task failures use the existing
retry endpoint; known invalid input offers replacement as described above.
Offline mode explains the connection requirement and existing Library
snapshot capability. No reminders or automatic backup scheduling are added.

## System archive tasks and ownership review

Root settings separate system backup and restore. `/api/system/archive/*`
provides capabilities, paginated task history, streamed upload/preflight,
paginated source accounts, searchable targets, version-checked choices,
explicit restore confirmation and source removal. System restores use the
asynchronous review flow only; the former synchronous `/restore` route is
removed. Normal accounts cannot access system previews, ownership choices or
tasks.

Migration `20261002_0042` adds `archive_restore_accounts`, keyed by preview and
source identity, with role, decision, target and optional source labels. Drafts
persist across refresh and paging. Their revision covers every choice, including
unloaded pages. Stale edits/confirmations return 409. Root maps to the current
Root; new ordinary identities need password reset; conflicting emails and every
ordinary source identity require explicit selection. Active restore locks
choices. Failure allows amendment; retrying the old task rejects changed
choices.

The worker verifies upload bytes and the full archive before writing. Global
PostgreSQL restore locking and model-defined table locks serialize competing
restore/business writes without requiring an empty target. Existing account
preference locks precede table locks to avoid lock inversion with normal
preference saves. Canonical rows, configuration, files, preference-adoption
choices, receipt and final task status commit together. Replaying a restored
archive creates no additional accounts, content or preference requests. The
task indicates when its ownership or configuration choices differ from the
original receipt or cannot be verified against it.

Migration `20261218_0073` records a pending preference-adoption choice for each
existing mapped account with portable preferences. `GET /api/preferences` and
preference-sync receipts expose the pending IDs; the app presents a persistent
in-context notice with “apply archived preferences” or “keep current settings”.
Only the account owner can resolve a choice. Applying advances ordinary field
revisions through the preference service; keeping discards the pending payload.
The same choice is idempotent, while attempting the opposite decision returns
409. Unsynced browser-local preference changes block adoption until synchronized,
so local changes are not silently lost.

Uploads expire for new confirmation after 24 hours; accepted restores can finish
later. Cancellation, removal and ownership updates share review locking. Task
history reports current artifact availability/expiry and parent tasks even on
queued/failed results. Export keys serialize concurrent requests; different
options with the same key return 409. SystemBackupRecord follows task state;
privileged terminal results are audited without source text or filenames.

The admin panel shows validated counts, an expandable content list, source to
target ownership rows and a final confirmation. Selection saves only a draft.
Cross-page review, search, stale-choice recovery, upload cancellation/lost-response
retry, Task Center re-entry, retry, download expiry and regeneration are supported.
Personal restore retains its additive behavior. Original stage checks are separate
from later release evidence; current deployment is recorded in `PROJECT_STATE.md`;
prior stage-four GitHub CI does not cover this working tree.

## Verification ownership

- `test_system_archive_integrity.py`: tampering, path/JSON limits, historical
  attachments, cancellation and transaction/file rollback.
- `test_archive_export_limits.py`: repetitive-content round trips, export/restore
  capacity parity, failed publication and cancellation during repacking.
- `test_system_archive_accounts.py`: explicit legacy mappings.
- `test_system_archive_configuration.py`: configuration round trip, unsupported
  legacy rejection, corrupt settings/references and SMTP admission.
- `test_system_archive_api.py`: v6 export and attachment round trip, retired
  synchronous restore route.
- `test_system_archive_tasks.py`: authenticated review, mapping, additive restore,
  idempotency, and per-account preference adoption/keep.
- `test_personal_archive.py`: owned scope, held versions, configuration privacy,
  archive filter and unavailable-account rejection.
- `test_system_archive_postgres.py`: new-instance identity/FK/password-reset
  recovery, full configuration restore/rollback/commit failure and bounded personal
  export with an edit during serialization.
- `test_personal_restore.py` / `test_personal_restore_postgres.py`: additive
  references, configuration reuse, preference opt-in, repeated archives, missing
  attachments, rollback, migration and concurrent PostgreSQL restores.
- `test_personal_archive_jobs.py` / `test_personal_archive_jobs_postgres.py`:
  upload, preview, confirmation, expiry, source removal, cancellation and errors.
- `test_personal_archive_auth.py`: real session-based owner/user/Root isolation.
- `settings-personal-backup.spec.ts`: three-size browser round trips, repeat
  submission, lost response, corrupt archive and Task Center re-entry.
- `settings-archive-replacement.spec.ts`: real bad-input replacement, file-input
  focus, expiry reupload, unknown-failure retry and additive restore. Its guarded
  fixture helper seeds only negative preflight state on synthetic accounts.

Run PostgreSQL cases with `SETTINGS_POSTGRES_INTEGRATION=1` and an explicitly
disposable database URL. Dated counts and outstanding gates belong to
`docs/execution/SETTINGS_COMPLETION_2026-09-30.md`.

- `test_system_archive_tasks.py` / `test_system_archive_tasks_postgres.py`: auth,
  saved mappings, expiry, cancellation/audit, concurrent admission, preference
  lock order and migration.
- `settings-system-backup.spec.ts`: three-size review, reload, offline, stale
  mapping, lost response and Task Center.
- `system-archive-new-instance.spec.ts`: opt-in fresh PostgreSQL restore,
  identities/configuration, repeat receipt, real download and expiry UI.
  `tests/build_system_archive_browser_fixture.py` creates synthetic input.


## Skill Bundle archive extension

### Context file extension (2026-10-02, local)

Personal v1 and system v6 archives also declare `context_files_version: 1` and
include `context_member_objects`, `context_bindings`, `continuation_revisions`
and `continuation_states`. Member bytes live at `context/objects/<prefix>/<sha256>`;
private storage keys are excluded. Queries follow the exported conversation scope.
Candidates, validation/export receipts and uploaded ZIPs are not archived. Older
archives without this extension retain their prior table set.

Preflight checks sizes/digests/file syntax and reference ownership, not semantic
correctness. Additive restoration remaps local conversation/version/binding IDs,
retaining external identity and mapping data as source information. Current/Index
bytes remain unchanged; historical references inside them are not silently
rewritten. Restored revisions use direct-files mode without former verification.
System restoration preserves canonical IDs. Both use rollback-aware member storage,
archive transactions and heartbeats. Parent relationships restore in a streamed pass.

Tests cover retained snapshots, Pair bytes, source binding, account scope,
idempotency, corruption, legacy omission, fresh system restore and rollback.
Migrated PostgreSQL tests pass personal and system restore/rollback; concurrent
export/cleanup and UI inclusion-list acceptance remain pending.

New personal v1 and system v6 archives declare `skill_bundle_version: 1`.
They add `skill_bundle_revisions`, `skill_bundle_members` and `skill_file_objects`
JSONL tables. Private file members are stored once at `skills/objects/<prefix>/<sha>`;
storage keys are omitted. They do not increase attachment statistics. Personal
queries include only the account's Skills and their revisions. System queries
include personal/system history and only referenced member objects.

Preflight checks paths, bytes, checksums, Bundle structure, source kind, owner,
revision uniqueness, current text projection and complete-Bundle identity. Files
are bounded by existing Bundle limits; uploaded scripts remain opaque. Missing
history with nonzero current pointers is rejected. Older archives without this
extension remain readable; unknown extension versions and undeclared files fail.

Additive restoration deduplicates complete Bundles separately from legacy text.
Equal instructions with different scripts remain distinct. Existing personal
current revisions and preferences remain selected while missing archived history
is merged; conflicting local revision numbers are remapped. Fresh system restore
rebuilds personal/system history after account mapping. Member writes share the
archive transaction's nested-rollback/commit/close lifecycle, and existing shared
objects must pass integrity checks before reuse.

Synthetic SQLite round trips and interrupted restoration are implemented in
`test_skill_bundle_archives.py`. Corresponding migrated PostgreSQL cases are in
`test_skill_bundle_archives_postgres.py` and require the existing disposable
integration database flag; unexecuted PostgreSQL cases are not a passing claim.
