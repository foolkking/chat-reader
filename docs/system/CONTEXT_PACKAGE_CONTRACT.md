# Context Package contract

<a id="restored-index-links"></a>
## Index navigation after a `.cr` restore

Keep the exact user-supplied Current and Index bytes. A restored revision can
carry `source_metadata.reader_links` for direct entries and `key_refs` in
the Index. Resolve each message in the copied conversation and each version
under its own message, including when both the original and a copy migrate
again. Unknown and foreign targets receive no mapping. Editing the Index
removes obsolete links. Restoring a retained Index reuses its own mapping.

The private offline snapshot can carry optional `reader_links` outside
the exported metadata. Older snapshots without this field still work.
The online and offline Index views resolve these links only during navigation.
Raw text, download bytes, validation status and external claims are unchanged.

## Recovery follow-up — worktree 2026-11-11 (not deployed)

Failed `context_return` task reads may add `result.context_return_recovery`:
an action (`retry`, `update_files`, `open_list`), allowlisted reason and an
owned, live conversation ID or null. The projection is read-only, checks the
current saved generation/private artifact lifecycle and at most one controlled
file's metadata. It neither hashes/decompresses the upload nor grants write
permission. Expired/released inputs, deterministic format/size errors and newer
saved files require review/reselection, not an unchanged retry loop.
The existing retry endpoint repeats this check under the task lock before
changing attempts or timestamps (410 expired; other adjustment cases409).
A valid transient failure retains its task, input and original24-hour deadline.
Worker ownership, SHA, member limits and generation checks remain authoritative.

Task Center links to the existing Current workspace; the already-mounted owner
Reader acknowledges a matching navigation without rebasing scroll. A different
conversation or read-only surface does not intercept it. An active source
editor uses its existing unsaved-edit confirmation before the workspace opens;
decline preserves the editor without falling through to route navigation.
The ordinary link does not bind a historical failure as a pending task. Current
progress still comes from the actual pending task or this session's submission.
The panel explains observed failures and exposes existing file selection; neither
viewing the explanation nor selecting a file submits it.

State/history/guidance/member reads have a20-second whole-response bound,
forward query cancellation and fence late bodies by authentication generation.
File-byte uploads do not inherit this short read deadline. Navigation obtains
the latest state before discarding a consented draft; failed reads keep the
editor, selections and old page. Loading is distinguished from saving.
Confirmed replacement suppresses the superseded terminal status only in the
current panel, not in task history. Pure success feedback lasts3seconds;
errors, conflicts, uncertain state and failed draft cleanup remain visible.
The follow-up below adds unknown-write reconciliation; physical-device and
exact-source CI acceptance remain separate. See the
[verification ledger](../execution/SMALL_HOST_OPERATIONS_2026-11-11.md).

### Confirmed writes and unknown receipts — worktree follow-up

The editor, selected files, drop and historical-member restore use one retained
intent per authentication generation/conversation in the existing query cache.
The intent retains the original base, File references and package request key.
It is not a disk copy, durable upload queue or cross-browser-restart guarantee.
Closing/reopening the workspace keeps it; a full document reload loses these
in-memory references. Editor drafts retain their existing separate Dexie rules.
Account changes retire callbacks/cache access, and the workspace keys its
write panel by conversation. No effect automatically resubmits bytes.

A valid successful response confirms the write before view refresh or draft
cleanup. A failed subsequent read says saved-but-not-refreshed and offers a
read-only refresh, not another PUT. Draft cleanup failure retains its own
explanation and existing draft deletion/download actions. Normal success stays
brief. Format/access/size/conflict rejections retain input and explain adjustment;
transport errors, 408, 5xx and malformed success bodies remain unconfirmed.

`GET /continuation/returns/by-request/{request_key}` checks live conversation
ownership and the indexed owner/type/original admission identity, including
terminal tasks. Its no-store response is `{task: {task_id, status} | null}`,
without payload, path or content. It does not require the retained upload file,
stage/hash input or wait for an admission transaction. `null` only means no
visible receipt yet, not rejection. An explicit retry retains the same key,
base and bytes; existing server admission deduplication remains authoritative.

For direct files, Check result reads current state, at most the submitted
members of the selected revision, then state again. Actual bytes (BOM/newlines
included) are compared within the existing1/8MiB limits, one member at a time.
A changed state or failed read stays unknown; matching current bytes confirm
the requested outcome, not which actor wrote it. Different bytes at a new
generation require comparison/reselection, never automatic rebasing. At the
original generation, an explicit same-intent retry may be offered; it is never
triggered by a GET. The unsubmitted counterpart is neither compared nor replaced.

Unknown-state recovery controls are outside the temporarily disabled write
fields; retained inputs and saved files can be downloaded, and Source/Read
remain usable. Historical restore retains the original bounded member bytes,
not a decoded/re-encoded preview that could remove a BOM. Already confirmed operations cannot
turn back into failed/unknown because a follow-up callback rejects. Uploads
still have no short20-second read deadline; stalled upload progress/cancellation
needs separate review and is not claimed solved by this change.

## Current contract — released 2026-10-19

This section describes Context export in accepted source `f3b331a` and
supersedes the historical release notes below. All production paths and manifest
changes shipped together; see [release and verification limits](../execution/FEATURE_RELEASE_2026-10-19.md).
The fixed default Skill distribution was not upgraded.

Context packages use `format = chat-reader-context-package` and
`format_version = "1.1"`. The canonical stream remains CanJSON v2 and
`conversation.canjsonl` keeps its existing purpose. Dedicated Context ZIPs
always contain a root-level `annotations.md`, including an explicit zero-count
document. The file is a readable projection, not an import or write-back
format, and is never placed under `continuation/`.

The package layout is:

```text
manifest.json
conversation.canjsonl
annotations.md
continuation/current.md
continuation/index.json
assets/...
```

`continuation/current.md` and `continuation/index.json` retain their original
paths, bytes, coverage, trust, fingerprint and revision semantics. Omitting
continuation members does not omit `annotations.md`. `included_content.annotations`
continues to mean structured annotation records in the canonical stream;
`included_content.annotation_document` separately declares the Markdown
projection. `files.annotations.md` records the actual UTF-8 byte size and
SHA-256. `extensions.chat_reader_annotation_export` records version 1,
`status=included`, the path, media type, count and source. The count is the
number of structured annotations included in the same snapshot and scope.
Continuation extensions are merged rather than overwritten.

Dedicated full exports include all current-account, non-deleted annotations,
including orphaned or otherwise unlocatable annotations. Partial exports only
include annotations whose message identity is proven inside the selected
message range; an unbound annotation is not guessed into a partial range.
For `reading_scope`, notebook prose and the notebook title have no message
anchor and are excluded. If any saved annotation references remain in scope,
the notebook keeps those links and empty paragraph positions for editing.
Otherwise the package omits the notebook and declares `included_content.notebook`
false. Full exports retain the original notebook. The conversation title and
description are still conversation metadata in both scopes.
The Markdown projection preserves saved quote/comment content and marks
`valid`, `remapped`, `needs_review` and `orphaned` states. It uses a dynamic
fence when a quote or comment contains backticks. It is generated from the
same repeatable-read snapshot as the structured annotation records.

Online `GET /api/conversations/{id}/exports/annotations` downloads all saved,
non-deleted annotations for the conversation and ignores page filters,
selection and current-message state. Offline annotation pages explain that
this standalone download requires the server; offline Context export still
projects the offline snapshot when the user explicitly includes annotations.
Uncommitted drafts are never exported.

CanJSON attachment bundles and offline Context/CanJSON bundles follow the same
split: when annotations are selected, they include `annotations.md` and set
the extension to `included`; when not selected, they keep the structured
selection false, omit the file and use `omitted_by_request` without a path or
hash. Plain streaming Markdown/CanJSON remains unchanged. Readers accept 1.0
packages without the document, accept 1.1 unknown safe extension fields, and
report a declared-but-missing or hash-mismatched document as an integrity
problem rather than as zero annotations. Return/update continues to process
only Current/Index and ignores user edits to `annotations.md`.

The editable Context acquisition and continuation-maintainer Skill runtimes
under `tools/context-skills/` understand and preserve this projection. Fixed
default ZIPs remain unchanged; reviewed builds are a separate local artifact
and must not be described as an upgraded default distribution.

## Historical release notes

Historical deployed implementation as of 2026-10-05; migration head `20261003_0046`.
Source `3f1d539` passed full CI and production acceptance. See the
[completion audit](../execution/CONTEXT_GOAL_COMPLETION_2026-10-04.md) for the
final approved scope and requirement evidence, and the
[deployment record](../execution/DEPLOYMENT_GUIDANCE_2026-10-05.md) for live verification.
Independent external model trials remain unverified; synthetic external Skill
walkthroughs are separately recorded. Earlier candidate/adoption designs are superseded.

## Product boundaries

Skill Bundle ZIP distributes capabilities; `.context.zip` delivers conversation
context; `.cr` restores application data. Users maintain context externally with
their selected personal or system Skill. Chat Reader does not call models or
execute Bundle scripts.

Context uploads belong to each conversation's workspace beside Reader Annotations.
There is no global Context page or ordinary transcript-import entry for Context ZIP.
Returns update Current/Index only, never Raw, attachments, annotations or notebooks.
The app performs no semantic validation, candidate review or adoption. Ownership,
file syntax/resource safety, stored-byte integrity and concurrent-write checks remain.

ZIP member collision checks compare case-folded NFC names without rewriting the
stored member spelling or bytes. Canonically equivalent duplicates and a file
used as another member's directory are rejected; unique Unicode names remain valid.

## Skill delivery

The three system defaults are the pinned user-supplied `context-acquisition.zip`,
`context-continuation-maintainer.zip` and `chat-transcript-normalizer-skill.zip`.
Public ZIPs match `tools/context-skills/default-bundles/` byte for byte. Normalizer
uses the legacy rescue category for compatibility; this does not add a fourth
default or claim a new Rescue implementation.

Uploads/replacements accept ZIP or Markdown. Markdown preserves instructions and
display name inside a compatibility Bundle, downloaded with the same name and
`.zip`. Packaging does not assert Context conformance. Settings expose replacement,
download and applicable metadata/preference controls; no Skill content/file-tree/
history viewer or browser editor. Current/Index reading/editing is separate.

Custom Bundles have immutable revisions and content-addressed members. Replacement
checks `base_revision`; stale writes conflict and exact current retries are
idempotent. Downloads pin revisions. Personal preferences survive system-default
resets and use existing fallback behavior on disable/delete. Root-only writes stay
separate from personal operations; legacy text reads remain compatible.

Local follow-up, 2026-10-05 (release tracked in PROJECT_STATE): selection is by
purpose, independent of interface language. New explicit choices mirror into both
existing locale slots under a per-account/purpose PostgreSQL transaction lock;
single legacy choices are reused, divergent legacy choices stay available until
the user explicitly selects a unified preference. Disabling/deleting only clears
references to that file. Upload deduplication compares the full Bundle within the
account/purpose, not the old locale. No schema migration or personal-file deletion
is needed. System defaults collapse equivalent legacy aliases using full Bundle
digests; distinct historical defaults remain explicit administrator choices.
Replacing/selecting/restoring a system default applies across both compatibility
locales. These operations do not change personal preferences. Management offers
three purpose tabs/rows with download and replacement, without cloning or a Skill
language picker. Normalizer follows the same resolved Bundle; failed online
resolution offers retry, never a silent built-in substitution.

The personal management panel captures its compatibility locale hint on opening.
Late account-preference hydration may translate labels but cannot change that
panel's list identity and unmount a chosen file, pending replacement or confirmed
receipt. Reopening uses the current language hint; changing purpose still uses
the existing dirty-state guard. Historical divergent selections and the API's
locale read compatibility remain unchanged; this does not merge caches across
accounts or change the selected Skill.

`python tools/context-skills/build.py --output apps/web/public/skills --check`
verifies public artifacts. Editable runtime trees are experimental sources, not
the bytes shipped as defaults.

## Package and Raw export

A package contains `manifest.json`, `conversation.canjsonl`, optional `assets/`
and optional `continuation/current.md` / `continuation/index.json`.
Raw-only and single-member packages remain valid inputs.

New dedicated online exports write canonical JSONL v2: initial `manifest` record
with `format=chat-reader-canonical-jsonl`, `version=2`; messages use
`current_version.content_markdown` and `number`; attachment occurrences are
top-level `attachment_ref`; source refs, annotations and notebook use their
canonical record names; the final `end` counts records/messages.
Historical versions required by annotation anchors are included. Notebook annotation
references are limited to exported owned annotations. Reading-scope export preserves
original sequence numbers and excludes attachments unrelated to selected messages.

The outer manifest declares conversation identity, scope, availability and a
path-keyed `files` checksum map. Package version, conversation revision and source
Continuation claims are distinct. Description, project context, annotations,
notebook and source display metadata are supplementary context, outside the
existing `chat-reader-content-v1` message fingerprint.

Context always delivers ZIP independently of attachment inclusion. Metadata-only
retains attachment identity/digests and explicitly reports omitted objects and
partial asset completeness. Source refs retain allowlisted model/timestamp and
conversation header fields, not arbitrary provider metadata. Generic canonical
export uses the same projection when source refs are requested.

<a id="return-target"></a>
## Direct file APIs and lifecycle

The return worker checks the package envelope before reading either note.
Both `conversation.id` and legacy `scope.conversation_id`, when present,
must match the selected conversation. Declared Reader packages must have a
supported major version (1) and at least one identifier. Conflicting targets
produce `CONTEXT_RETURN_TARGET_MISMATCH`. The task directs the user to select
the right package or open the original conversation. An identical retry
cannot write to the target. This check does not grant access or authenticate
the document. Owner and generation checks still apply at write time.

An untyped hand-written ZIP with an empty manifest has no source identity.
It retains direct upload semantics, as do individually selected Current and
Index files. The editor synchronously blocks navigation, drop and close until
the local discard settles. A failed deletion preserves the edit and its guard.

- `PUT /api/conversations/{id}/continuation/files`: Current Markdown and/or Index
  JSON, with `base_generation`. Single-member updates inherit the other member.
  Current limit: 1 MiB; Index: 8 MiB and JSON object syntax, without semantic schema
  validation. Exact retries are idempotent; conflicting writes return 409.
- Saves atomically advance generation and offline revision. Keep the latest three
  snapshots, queue unreferenced physical objects for cleanup, and retain shared
  objects. Legacy `adopted_revision_id` names the selected snapshot internally;
  it does not represent an adoption step.
- Mutations refresh and lock the owner account before locking the conversation.
  With authentication enabled, an unavailable/inactive account is rejected even
  when the request authenticated before disable/delete. The same transaction
  fence covers final return-upload admission and worker file application.
- `POST /continuation/returns`: private expiring ZIP, base generation and
  idempotency key; processed by the existing worker. Manifest/Raw entrypoint presence
  distinguishes packages, but Raw is not compared or imported. Only the two
  standard Continuation members update storage. Missing members inherit saved files.
  Successful uploads are removed. Failed uploads retain a 24-hour retry/expiry
  lifecycle. Worktree follow-up2026-11-11: successful publication atomically
  requests disposal, and the existing bounded maintenance lane removes private
  input bytes before deleting their receipt. Failed unlink retains a retryable
  cleanup record without changing member/task success. Expiry shares the
  existing20-artifact batch; processing/cancelling uploads are protected.
  Other archive uploads and user sources are excluded. See the
  [artifact boundary](ARTIFACT_LIFECYCLE_CONTRACT.md#private-context-upload-reclamation--worktree-2026-11-11).
- `GET /continuation`: generation, selected revision and owned
  `pending_return_task_id`, allowing reconnection after reopening.
  Revision/member reads are owner-scoped, no-store and nosniff. Absent members
  return 404; corrupt stored members 409; foreign conversations 404.
- Legacy candidate routes return 410 after ownership checks, are absent from
  OpenAPI, and cannot be revived by task retry. Old validation jobs fail with
  `CONTEXT_VALIDATION_RETIRED`. Private historical tables/services are retained
  for fixtures and compatibility only.

## Reader workspace

Deployed implementation, 2026-10-05: the first visit to Current/
Index shows a short inline guide. The account-scoped browser settings remember
the visit; the guide can always be closed/reopened. Optional preparation uses
the actual selected maintenance Skill and a normal Context export, without model
execution or semantic validation. Offline preparation uses the cached system
Maintainer Bundle and reconnects for updates.

`GET /api/conversations/{id}/continuation/guidance` is owner-scoped and read-only.
It counts nonblank canonical messages and Unicode characters outside the union
of Index segments inside its declared coverage. Only matching conversation
identity and usable integer ranges yield a numeric advisory. Unknown custom,
foreign, out-of-bounds or unreadable Index data returns unknown, not a made-up
uncovered count. A local order digest retained on Index writes detects later
insertion/deletion/reordering in those ranges; it does not validate semantics or
infer coverage from a Current save. Existing legacy files with no binding use
their declared ranges; this is not a source-fingerprint verification.

At 100 uncovered messages or 60,000 uncovered characters, the AI export surface
offers one dismissible link into the guide. No reading popup or required
maintenance step. Closing suppresses the same index/range milestone until another
threshold-sized increase; per-conversation mute is reversible in the guide.
Hints use account-isolated Dexie settings and remain dismissible if storage fails.
Quick start is an optional three-step list in the empty library and Help.
Navigation from export to the guide preserves options and task references.
Export result reuse includes the saved-file generation and Reader's known source
revision; after a file update, regenerate instead of offering the earlier ZIP.
Unknown file status provides retry without disabling the Raw-only choice.

Desktop uses an expandable side panel; mobile a full-screen surface. Current and
Index are primary reading destinations; Update files and History are separate.
Current uses existing Markdown rendering with collapsed frontmatter and full source
access. Index has grouped views and readable fallback values. This is presentation,
not validation.

Drop Markdown on Current, JSON on Index, or Context ZIP on either to update its
present members. Clickable upload supports keyboard/mobile. One file per drop;
wrong-tab formats do not mutate data. Unsaved edits require explicit discard before
replacement/navigation. Failed updates retain drafts and expose retry; saves use
the generation captured when editing begins. Immediate in-flight writes block
duplicates and close; background return tasks may continue after closing.

Current/Index can be edited and downloaded. Current/source Find searches literal
text across Markdown inline formatting, counts up to 500 matches and scrolls only
the workspace. Browsers with CSS Custom Highlight support display match colors.
Index search covers all chapters/segments, not just the first displayed page.
Explicit message IDs navigate through the current conversation's canonical Reader
resolver; a failed ID is never silently replaced by a sequence. Sequence-only
links say "View current message N" and are not verified historical locators.
The Reader retains the selected member and Index query across closing/reopening.
Explicit Index navigation cancels in-flight startup position restoration; dialog
keyboard events do not scroll the underlying Reader.

History fetches fresh state before displaying its three rows. A member can be
previewed and explicitly restored through the direct files PUT with the generation
captured at preview time. The counterpart remains unchanged; stale restores fail
without overwriting newer files. Restoration creates a normal saved snapshot.

Working editor drafts use the existing account-scoped Dexie settings store with
`continuation-draft:` keys. They retain text, base text, server generation and a
local version; reload offers an explicit Resume draft action. Concurrent edits to
one recovered draft fork local records on version conflict. Pending writes are
fenced by the authentication generation. Save/discard waits for local writes and
clears only the matching local version. Restoring original text clears the draft.
Storage failure keeps in-memory text and offers retry/download; it never claims
durable success. Server conflict keeps the draft and allows comparison against a
pinned latest file; explicit update still checks that comparison's generation.
Saved drafts appear in the sync center and pending signout/cleanup guard. Recovery
exports contain the actual Markdown/JSON files. They are excluded from Context,
Share and offline conversation packages. Authorization expiry locks access while
retaining the account's local drafts. New authenticated negative/cleanup gates remain
separate from auth-disabled editing tests. The authenticated suite now covers
expiry/reload, switching accounts and same-owner recovery, actual IndexedDB write
and cleanup failures, scoped recovery export and changed-draft signout rejection.
When server save succeeds but draft cleanup fails, the refreshed draft list exposes
the retained record for explicit removal; removing it does not save another server
revision. The eight-case authenticated gate also passes after the backend account
fence; full release acceptance remains separately tracked in the execution record.

## Re-export and external compatibility

Full exports include selected saved members with
`extensions.chat_reader_continuation_export.status=included_without_validation`.
Frontmatter coverage/trust/fingerprint fields remain source declarations. The app
does not compare semantic prefixes, rewrite claims or enlarge coverage. Raw-only
choice omits members without changing storage. Partial exports omit Continuation;
corrupt optional objects fall back to Raw-only without publishing half the saved
set. Publication rechecks source revision, supplementary dependency digest and
saved-file generation, rejecting concurrent source changes.

Dedicated online Context builds stream canonical JSONL records and batches of 100
message bodies/reference rows. Only bounded identity metadata is retained; the
selected-range message budget excludes earlier history. Attachments, annotation
anchors and annotations stream too; source refs use batches of 100. Individual
records/notebooks remain subject to the CanJSON line-byte limit. Object, entry,
expanded and compressed limits use the existing bundle configuration.

Permanent worker exports use the existing PostgreSQL repeatable-read snapshot.
Publication rechecks the live source/account, asset status, source revision,
supplementary digest and saved-file generation before and after ZIP validation/I/O.
The final permanent-export check shares locks on owner, conversation and ordered
asset objects until the worker transaction completes. Read-only temporary snapshots
do not take locks. Snapshot consistency never substitutes for current authorization.

Copied asset streams must match stored size and SHA-256. Missing objects remain
honest partial Raw packages; damaged included bytes fail instead of being advertised
as complete. Metadata-only export does not require intact binary content. Failure,
cancellation and transaction rollback remove registered staging/final files. Physical
result paths are unique per build; user-facing download filenames stay unchanged.
Errors use `CONTEXT_EXPORT_*` codes with localized retry/reselection instructions.
This is delivery integrity, not semantic validation of saved Current or Index.

The fixed experimental runtime reads canonical v2 and legacy CanJSON 2.1,
normalizes legacy scope/array files, rejects conflicting declarations, and applies
bounded ZIP/JSON parsing. The actual pinned Skill readers accept canonical v2 but
do not contain the legacy 2.1 adapter. Tests execute only reviewed, checksum-pinned
reader modules in the test process against actual exported bodies, versions,
attachment bytes/locators and fingerprints. App uploads never execute them.

The reviewed Maintainer supports OLD Continuation + NEW Raw materialization via
`--previous-package`. A complete member-inventory digest binds each input separately
from message fingerprints. It creates a NEW-Raw/OLD-Pair overlay, computes fresh
checks, pins external semantic inputs and requires explicit supplementary-context
review. Historical repair cannot inherit ranges at or after the chosen repair
boundary. Later unchanged wording is not evidence of semantic independence.
Both source inventories are rechecked; output preserves NEW Raw, assets and other
retained members. Same-volume exclusive publication refuses existing/concurrent
output files. Assets stream through bounded copies rather than whole-file reads.

Explicit stale Evidence locators require repair even if newly computed content and
locator fingerprints match Raw. Source fingerprint profiles/values are unchanged;
global attachment occurrence indexing and Fragment/Index sequence lookup avoid
repeated full rescans. The shared reader is 1.0.1; the reviewed writer is 1.1.0.

These reviewed sources are not shipped in the exact pinned defaults. Separate
`.review.zip` builds leave those defaults intact. See the actual
[Skill inventory and standalone migration guidance](CONTEXT_SKILL_MIGRATION.md)
and the linked dual-package workflow. App tests cover a real worker export →
external writer → return → append → new export → dual writer → return → re-export
cycle. They prove byte/storage behavior, not arbitrary external semantic judgment.
Separate review Bundles are generated for delivery. A documented
[synthetic semantic walkthrough](../evidence/CONTEXT_SEMANTIC_WALKTHROUGH_2026-10-03.md)
reviews proposal/adoption, revision-specific verification, corrections, scope,
unknowns and full-tail reconciliation. Independent external model trials remain
unverified; this walkthrough does not assert arbitrary model correctness.

## Offline, archives and deletion

Offline package v3 optionally embeds selected Continuation on the conversation and
allowlisted `source_refs` on each message. Existing Dexie v2 records retain these
optional fields without a schema/store change. Legacy v1/v2/v3 absence is valid.
Offline canonical/Context exports preserve cached source metadata. Cached
Current/Index are readable; updates require online access. Account isolation and
lease locks protect these bytes. See [Offline contract](PWA_OFFLINE_RESILIENCE_CONTRACT.md).

V3 also carries optional `annotation_versions` on messages, limited to live anchors
owned by the requesting subject and fetched per message batch. Canonical export
includes only versions needed by exported annotations. If an older package lacks
an anchor body, its quote/comment remain; `version_id` is null, the original ID is
retained as `unavailable_anchor_version_id`, and the UI reports missing history.
It is never rebound to the current body. Notebook references to excluded annotations
are omitted. Message bodies remain current-version-only for Reader/fingerprints.

Optional `project_context` preserves project name/description; description changes
advance affected conversations' offline revisions. It follows the offline description
export option. Raw manifest extension `chat_reader_offline_snapshot` declares
project-context availability and the missing annotation-anchor count. Supplementary
context remains outside message fingerprints. Asset metadata retains digests even
when bytes are omitted; available files have independently checked hashes.

Real browser coverage includes Normalizer source metadata through actual worker
download, app ingestion, disconnected reload and export; the fixed app reader
compares content/locator fingerprints while the canonical parser checks the full
reference graph. The legacy probe removes optional fields from a real package to
exercise old v3 compatibility. It does not replace all v1/v2, permission or quota gates.

Personal/system `.cr` preserve Bundle versions/members and Context bindings through
their archive extensions, excluding temporary returned ZIPs. Restore remaps relations
and resets validation claims. Conversation/account deletion retains shared objects
and queues cleanup. See [Data archive contract](DATA_ARCHIVE_CONTRACT.md).
Share excludes private Context files and personal Skill objects.

The deployed migration and whole-site UX acceptance are recorded in the completion
and deployment records linked above. Independent external semantic use remains
unverified. Guidance checks, failed attempts and skips are tracked separately in
[the guidance execution record](../execution/CORE_GUIDANCE_2026-10-05.md).
