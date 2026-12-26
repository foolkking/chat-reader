# Task And Offline Retention Contract

- [核心数据差分备份](CORE_BACKUP.md) · 导入原件、索引、草稿和临时离线包不进灾备。对话级离线包 180 秒到期；下载租约有效时保留。

Last reviewed: **2026-12-27** (code contract).
Task visibility, draft admission expiry and physical source retention are
separate policies; none implies a general scheduled purge.

## Scope

This document is the current authority for the retention semantics that connect
the global Task Center, server-built Offline Packages, and the downloaded
browser Offline Library, plus temporary download results. Automatic expired-export
reclamation is defined by the Artifact Lifecycle Contract. Unreferenced orphan files remain manual. Server backup retention is defined in deployment.md.

### Offline storage distinction

The browser's imported Offline Library is local Dexie/IndexedDB plus Cache
Storage. The server's `OFFLINE_STORAGE_DIR` is separate: the worker builds a
`.crpkg` there so the browser can download and import it. This is a temporary
**delivery** artifact, not another canonical copy of the conversation. The Web
queue creates one conversation at a time; project/all requests are rejected for
new server packages. Existing legacy project/all artifacts remain eligible for
expiry cleanup. From successful publication (not enqueue), metadata and new
downloads are available for **180 seconds**, or until successful replacement
if earlier. Replays do not refresh the window. A 404 tells the existing client
to regenerate only the affected conversation. Active transfers renew their
lease; expiry does not interrupt them. The worker rechecks leases and file
ownership in a bounded maintenance pass between jobs. This is a local
candidate, not a deployed production policy. Physical deletion may lag expiry
while busy, after a failed unlink, or until a crashed transfer's lease expires.
Missing files can be reconciled; unsafe or shared paths are not unlinked.
Neither this cleanup nor replacing the server package evicts a local download,
canonical asset, import source, or `OFFLINE_STORAGE_DIR/.reader-extension/`.

## Current matrix

| Object | Current window | What expiry/replacement means |
| --- | --- | --- |
| Staged adaptive-import source and parser-derived files | Originals remain available for retry until the first-upload 24-hour ceiling; active queued/processing work is protected. An expired preview draft independently retires its draft, normalization checkpoints, message spools and interrupted text sidecars, archive/draft atomic-write temporaries, verified-prefix receipts, progress receipts, JSON/SQLite indexes and journals, crash-left CanJSON scratch files, and private `.commit-units-*` directories on the next bounded maintenance pass. | Successful canonical commit schedules durable cleanup only after its database transaction commits; confirmed abandonment also cleans after commit. Draft expiry clears only derived parsing state and preserves uploaded originals plus saved field/group mappings so the user can explicitly rebuild. ZIP catalogs and extracted members remain during the source retry window because the catalog currently carries user-selected archive classifications and reference choices. Once the first-upload deadline is reached, a full-source receipt removes all session files and import-operational rows; canonical attachment objects from a successful import are never reclaimed. Retries, source replacement and exclusion of the earliest source do not reset the 24-hour deadline. Active workers are protected; failed filesystem cleanup remains retryable and refuses symlinks/reparse points or paths that cannot be proven to belong to that session. |
| Personal/system `.cr` restore upload | Up to 24 hours from first upload; retries do not extend the deadline | Failed preflight/restore remains retryable until expiry. A queued/running restore protects the source, including after admission near expiry. Successful restore or explicit discard commits a durable release intent, then immediately attempts unlink; failed cleanup stays tracked for bounded retry. Expiry reclaims terminal, inactive uploads. These operational inputs are excluded from core data backups. |
| Terminal Task Center result | `TASK_TERMINAL_RESULT_RETENTION_SECONDS`, default 600 seconds; accepted range 60 seconds to 24 hours | `/api/tasks/active` may return committed, failed, or cancelled jobs/imports completed inside this window so users can reopen a result after navigation or refresh. Falling outside the window removes it from this active-result view; it does not create or promise a permanent task history. |
| Merge admission receipt | While its owned `BackgroundJob` exists; not limited by the terminal-result window | Read-only request lookup and same-key replay return the original task across statuses, including failed/cancelled. This creates no permanent history UI, new retention promise or automatic retry. |
| Batch-deletion item checkpoint (local supervised follow-up) | While the owned task exists; Task Center visibility is still separate | Explicit retry after administrator interruption preserves a valid committed `next_index`, processed counters and both success/failure receipts. Only remaining items run; earlier failed items are neither silently replayed nor dropped. No permanent history or new purge policy. |
| Completed account deletion with pending file cleanup | Until cleanup completes | Canonical deletion remains committed. `/api/tasks/active` includes a separate bounded window of up to 20 pending cleanup results beyond terminal retention, without consuming the active-job limit. Tasks groups them under Needs attention and retries only remaining cleanup; file keys stay in the worker payload. This is unfinished work, not a permanent completed-task history. |
| Explicitly discarded import with unfinished source cleanup (2026-11-11 worktree) | Until explicit cleanup retry confirms removal | At most20 owned canceled sessions appear in a separate Needs attention window, outside active-job slots/terminal expiry. The private receipt remains on ImportRecord; retry never re-analyzes or imports. Paused, failed, completed and expired drafts do not acquire disposal intent. Approved account deletion transfers only these unfinished receipts to the deleting Root owner. No automatic purge/retry or new history service. |
| Temporary user-facing Export | Successful publication pins the Root policy: default 180 seconds, allowed 1–60 minutes | Explicit close requests early release when enabled. Active downloads are protected; expired files are reclaimed by the worker, and retained task metadata allows regeneration from current owned data. Legacy deadlines remain unchanged. |
| Current server Offline Package | One conversation; 180 seconds after publication | New server packages cannot contain a whole project/library. The worker honors active download leases, unlinks the file before retiring the artifact row, and retains task metadata. Existing browser Dexie/Cache Storage copies are local and unaffected. A failed replacement does not revoke the prior package early. |
| Verified extension release cache | One authenticated snapshot per configured publisher source | `ReleaseStore` keeps the current neutral extension ZIP under `OFFLINE_STORAGE_DIR/.reader-extension/` so the service can serve the verified package when upstream is unavailable. It is a regenerable distribution cache, not a user's offline conversation library or canonical application data. |
| Superseded server package | Unavailable once replacement commits | Try cleanup after commit; a blocked or failed unlink remains tracked for the periodic expiry pass. |
| Unreferenced orphan/staging Offline files | No automatic retention deadline | `ARTIFACT_CLEANUP_GRACE_HOURS` defaults to 24 hours and is only a technical race-safety minimum. After the grace period, an unreferenced file may appear in a dry-run report. Deletion still requires an explicit category plus exact confirmed tokens and a fresh safety recheck. Automatic cleanup is disabled. |
| Downloaded browser Offline Library | Browser-managed, no server TTL | Imported data lives in the Library Dexie/Cache Storage boundary until the user updates/removes it or the browser evicts storage. Server package replacement or Task Center expiry does not delete an already imported local library. Persistent-storage approval reduces eviction risk but is not an infinite-retention guarantee. |

After a selective append commits, its source and draft are retired like other
successful imports. The remaining authenticated status/idempotency receipt is
limited to the target, result counts/flags, and a fixed-size digest of the
submitted decision; it does not retain selected indexes/ranges or source
content. The owner may read that final result and repeat the identical confirm,
but cannot reopen choices or submit a new selection. Native conversation
append reads canonical rows and creates no import-directory files, so cleanup
retires its database draft without treating a missing imports directory as a
missing storage mount.

## Re-entry contract

- After an import commits, the task result links to the surviving conversations
  owned by the requesting account. The primary result comes first when available.
  Cleaning the original upload preserves these links and the cleanup receipt.
  The active list omits the consumed analysis action. Clients already following
  the analysis can still fetch its individual receipt. Opening a result in the
  current tab dismisses the Task Center. Opening a new tab leaves the list open.

- Supervised task/scan recovery (local 2026-11-13) recognizes independent
  `execution_state=stopping` even while canonical status remains processing.
  An acknowledged request leaves the queue occupied until exit/outcome checks.
  Re-entry and failed reads retain a bounded read-only check, not an automatic
  cancel/retry. Partial scanner rows remain retained and non-applicable.
  Existing owner cancellation permissions and terminal-result windows are unchanged.

- Merge recovery (implemented 2026-10-09) checks the owned original request without
  queueing work. Only an explicit missing receipt permits original-key resubmission;
  a failed read is not absence. Finding a failed/cancelled task does not restart it.
  A completed receipt can link to the merged conversation after active-result expiry,
  but deleting that conversation does not guarantee the link remains readable.
  The receipt does not keep sources or results alive. No purge policy changes.
  See [API semantics](../api-reference.md) and
  [the audit and verification limits](../execution/ux-audit-merge-admission-2026-10-09.md).

- Offline task recovery (implemented 2026-10-08) opens Offline & sync and finds this
  device's matching download; missing local records require an explicit download.
  It does not equate server completion with local import or automatically retry.
  A fresh recovery does not rewrite the earlier failed server job or extend its
  visibility window. See the [offline recovery contract](PWA_OFFLINE_RESILIENCE_CONTRACT.md#task-center-recovery--2026-10-08-worktree-not-deployed).

- Cancelled noise scans appear under Cancelled only while the bound task is in
  the terminal-result window. General pending scan reads omit expired cancelled
  jobs; explicit owned scan/latest-import reads remain available. Cancellation
  does not delete partial scanner records or committed imported conversations,
  and does not make incomplete candidates applicable. Explicit dismissal uses
  the same review receipt as other ended results. See
  [scan execution](CONTENT_CLEANUP_CONTRACT.md#scan-execution-and-cancellation-local-2026-10-08).

- A READY noise scan with zero candidates appears in Completed only while its
  committed job is returned by `/tasks/active`. It creates no Needs attention or
  sidebar reminder. Retained import completion can also open the result. Explicit
  Done/ignore removes the review and commits a small dismissal receipt on the
  existing job; the dismissed task has no result row. The receipt can support
  owner-scoped repeat DELETE/read-only recovery after the active-result window,
  while the underlying job exists. No permanent history UI, new purge schedule,
  or canonical-message deletion is introduced. See the
  [cleanup contract](CONTENT_CLEANUP_CONTRACT.md#empty-results-and-dismissal-local-2026-10-08).

- Local cleanup completion (2026-10-07) reuses its noise-scan BackgroundJob. The
  terminal-result window starts again at apply completion, permitting **View
  cleanup result** after reload. Only counts, bindings and time are retained, not
  removed text. Expiry hides the row from the active-result list; an owner-scoped
  outcome/replay can still use the underlying receipt. This adds no permanent task
  history UI. Details: [Content Cleanup Contract](CONTENT_CLEANUP_CONTRACT.md#completion-recovery-local-2026-10-07).

- Task rows separate the localized operation from optional `source_label` and
  allowlisted `export_format`. Source titles are captured at submission; batch
  exports retain at most the first two titles in selection order, each bounded to
  160 characters. Missing legacy metadata remains absent rather than guessed.
  The compatibility `label` field remains. Reads never expose the whole payload.
- Submitted server time is shown through seconds, with full accessible date/time.
  In progress, Failed, Needs attention, Completed and Cancelled have distinct
  groups. Partial results belong under Needs attention. Only active work displays
  a progress bar; errors retain the full recovery text. Single-package exports
  commit both counters as 1; terminal single-item counters are omitted.
- Retry/cancel preserves keyboard focus when a row moves between groups, without
  stealing focus from another control. Dismissed terminal notifications are not
  reintroduced by the short-lived local completion state. Mutation and late task
  lookup callbacks must still belong to the current authentication generation
  before changing cached rows, notifications or recovery errors.

- Closing Tasks does not cancel work or delete canonical data. Explicitly closing
  a temporary export result releases its usage under the export policy; it does not
  delete the task record, an Offline Package or an already downloaded local file.
- Active work remains discoverable independent of the terminal-result window.
  The window starts only after `completed_at`.
- A recently completed Offline Package can reopen its download action while its
  terminal task result is visible. This never extends the 180-second download
  window. Regenerate an expired package from the current owned conversation.
- Task result visibility must never be described as permanent history.

## Related 24-hour values

The following values are separate and must not be inferred from the Task Center
or Offline Package contract:

- legacy Export artifacts keep their previously recorded deadline; new user-facing
  exports use the Root-controlled short lifetime above;
- archive restore uploads have their separate 24-hour admission lifetime; success
  or explicit discard requests immediate deletion, while active restores are protected;
- Import drafts default to a 24-hour admission TTL, not automatic deletion of
  their staged sources or completed canonical conversations;
- attachment upload sessions default to a 24-hour TTL;
- artifact cleanup grace defaults to 24 hours but grants no automatic deletion.

Changing any one of these values does not implicitly change the others.

Historical `session_state=COMPLETED` alone is not evidence of a committed
import: a legacy migration populated that value. Operational cleanup must join
the actual import status, canonical/source references, active jobs and verified
owned files. The November10 approval removed only nineteen verified old
unsuccessful sessions through the existing cancellation/disposal path, retained
the recent failed source and all successful sources, and did not create a purge
schedule. A missing source file or unknown state remains a reason for review,
not permission to delete canonical data.

## Operational evidence

Protected diagnostics expose the configured terminal-result window and only
aggregate visible counts/ages. Artifact diagnostics expose aggregate cleanup
categories and completeness, never paths or user filenames. The publication,
manual cleanup, and race-recheck details remain in
[Artifact Lifecycle Contract](ARTIFACT_LIFECYCLE_CONTRACT.md) and
[Cleanup Contract](CLEANUP_CONTRACT.md).
