# Performance and Capacity Contract

This contract defines how Chat Reader capacity is measured and how the results
may be interpreted. It does not promise unlimited conversation size and it does
not authorize production stress testing.

## Measurement boundary

- The build input excludes runtime `storage` directories. It admits the named
  storage source files and the shared chunk writer when present. A checkout
  that references the writer but lacks the file fails before build. The
  pinned older baseline retains its original file set. The image check loads
  both Web and extension upload modules. A local runtime with mounted sources
  is diagnostic evidence only. The hosted runner still requires its own
  source fingerprint, complete build, resource checks and results.

- Large fixtures run only in an isolated Linux stack with PostgreSQL, API,
  worker, production Web build, and Chromium.
- King production is limited to health, resource, version, and lightweight
  read-only checks. Synthetic 10k import, restore, CPU, and memory-pressure
  tests are prohibited there.
- Fixtures use seed `20260814` and fixture version
  `release-d-reader-capacity-v1`. They contain no user content.
- Raw evidence belongs to the corresponding GitHub Actions run. Test and build
  caches downloaded locally belong in an operator-designated directory outside
  the repository.
- Three browser cold runs are reported with median and worst values. Warm
  revisit is measured separately.
- Each capacity case also writes its complete unfiltered measurement JSON to
  the uploaded test-output directory before assertions. A body-only Playwright
  attachment is not durable evidence with only the list/gate reporters.
- API and worker RSS are sampled from Linux `/proc` every 50 ms. This is a
  combined process working-set measurement, not a user-device memory promise.
- System archive restore runs in a fresh isolated PostgreSQL database.
- Query decisions use `EXPLAIN (ANALYZE, BUFFERS)` against deterministic
  synthetic data. A sequential scan alone is not evidence for an index.

<a id="simultaneous-users"></a>
## Simultaneous mixed operations

`scripts/performance/capacity/run_users.py` accepts `MATRIX_PROFILE=simultaneous`
for the configured 5, 100 and 1,000 accounts. `expanded` uses 150 and 1,100
at 512 MiB and 1 GiB. The existing launcher restrictions still apply. In
particular, the original 256 MiB compact operations launcher accepts only
the operations and peers drivers. The burst runs use the extension fixture and
the multi-user gateway backlog. Each run starts with an isolated database.

In `Concurrent Reader users`, the manual `burst` choice defaults to `disabled`.
Select `simultaneous` for all three tiers or `expanded` for the two larger
tiers. Both require admission, cohorts and preload to be off. The 512 MiB
burst uses compact Web. The other burst tiers use the standard stack. A
standard 256 MiB burst does not certify compact Web at 256 MiB. Preserve the
separate compact peers run, browser-paced login and five-user cohorts.

Pushing a test branch matching `codex/core-burst-standard-*` selects the
same three simultaneous tiers. `codex/core-burst-512-*` selects only the
100-account tier for diagnosis. `codex/core-burst-compact-256-*` measures
the same five simultaneous participants with compact Web, separately from
the standard 256 MiB control. It requires the candidate, the original
simultaneous driver, both operations flags and no archive, preload or
ordinary compact override. Branch selections do not apply to a manual
dispatch. These jobs require a fresh GitHub-hosted Linux runner. The 512 MiB
job alone cannot qualify the matrix. A push receipt establishes the source
revision only. Use each attempt's `run.json`, `candidate/result.json` and
`candidate/events.jsonl` to check the workload and outcomes.

Under `codex/core-burst-512-pair-*`, two independent hosted jobs measure
the five-account `peers` and 100-account `simultaneous` workloads. Each
job runs the current driver twice on the same runner, first with service
revision `83f9c9ac2ac1b6d65b1f483c2060bc86977b0f0c` and its pinned build
fingerprint, then with the pushed service. Each stack has a fresh database
and cgroup. Compare `control/candidate/` with `candidate/` within that job.
An invalid control or failed cleanup stops the pair. A control workload
failure still allows the independent candidate measurement but fails the
job. The `pair-worker-` subprefix also runs API shards 3 and 4 for process
isolation, task delivery, model registration and supervisor checks. This
comparison leaves the historical archive baseline unchanged.

The `pair-worker-idle-` subprefix adds the same observation to both sides
before provisioning. Allow eight seconds for the startup handoff to expire,
then sample five times at fourteen-second intervals. Each sample requires
a fresh worker heartbeat. The transaction delta includes the external probes.
Compare `stage_stats.no_clients` separately from active rounds. A healthy
idle window cannot qualify a failed workload.

`pair-worker-full-` also runs all four API shards. The separate push
prefixes `codex/core-burst-1024-` and `codex/core-burst-expanded-` select
the existing 1,000-account test and the 150/1,100-account extension,
respectively. They do not replace the three-tier standard run. Sampled
`cpu_ticks_live` excludes exited children. `cpu_ticks_reaped` accounts
for waited-on children under the parent's role. A process can change
attribution between samples. Use cgroup CPU for totals.

Provisioning is serial. A barrier starts each of five measured rounds. Each
account rotates through ordinary JSON, extension ZIP, selective append with
receipt replay, edit with a stale version check, and Reader, search, position,
Markdown and offline download. Compare the completed archive and attachments
with the expected bytes. Verify ownership, denied reads and writes, storage
charges and the original and replacement sessions. Revoke the device.

Count requests from complete body dispatch through response closure, including
errors and timeouts. Keep participants, maximum outstanding requests, completed
journeys and interrupted journeys separate. The first failure stops new steps
and subsequent rounds. Account setup, simultaneous client requests, concurrent
server execution and sustained throughput are separate measurements. Keep the
earlier deadlines of individual operations. The burst sets a 60-second upper
bound on individual socket timeouts. No bearer credentials, URLs or message
contents belong in the event stream.

<a id="round-evidence"></a>
### Per-round evidence

After teardown the simultaneous and expanded clients replay `events.jsonl`
into `result.json` under `round_metrics`. For each round and role, report
accounts assigned, accounts that fully dispatched a request, peak outstanding,
outcomes, response headers, request closure, summed request time per sender,
completed journeys and the first and last completions relative to stage start.
Throughput counts completed journeys per measured stage second. Distribution
percentiles use nearest rank. An empty sample has `n=0`. An early response
before the body was sent is separate from fully dispatched requests.

Each account contributes at most one maximum to each queue and execution
distribution in a round. Repeated identical status and phase observations
bound how long the client saw no change. They cannot establish when a worker
claimed a job. A journey requires the matching role completion, even if the
server already returned a committed state. `journeys_complete` can be true
while `complete` is false if the final resource sample fails.

Reconcile participants, rotations, transport counters, timing distributions,
scenario outcomes and stage results. A missing or inconsistent journal fails
an otherwise successful run with `round_evidence`. Keep the original failure,
the separate `round_metrics_error` and any earlier reconciled rounds when a
run already failed. This replay issues no requests to the measured services.

For simultaneous and expanded runs, `queue_after_stop` is a single database
snapshot taken after stopping the clock and before teardown. It covers all
remaining rows in this isolated run, including previous rounds. Workers can
progress between the first client error and the snapshot. Unclaimed ages
describe the observed queue entry, not the lifetime of an original request.
Resource backoff can reset the attempt count and start time. Those receipts
stay separate from unclaimed work. `retried_or_deferred` counts tasks with
visible retry or backoff evidence, not total retries. Analysis lives in
`background_jobs`. An import must have a matching queued, running or completed
commit state to count as a separate operation. `unconfirmed_imports` includes
analysis and ambiguous receipts and must not be added to the task total.
A missing snapshot fails a successful run with `queue_evidence`. On an
existing failure, check `queue_snapshot_error` alongside the original cause.

After successful simultaneous or expanded journeys, verification and the first
Web return, `foreground_elapsed_s` records the original foreground finish time.
`queue_drain` then samples the database once per second until every remaining
job and import is complete. All six foreground kinds must still have one
completion per participant. Unconfirmed imports, retries, failures, decreasing
counts or 60 seconds without a completion fail the run. The compact layout
checks the heartbeat and returns to Web again after draining. Other layouts
check service liveness. `elapsed_s` includes these checks. The final
`queue_after_stop` snapshot still runs on failure. On an early client error,
there is no drain stage and no inference that queued work would finish.

## Fixture profiles

| Profile | Contents |
| --- | --- |
| Plain | Bounded Chinese/English-equivalent text, headings, and lists |
| Math heavy | Inline/display math plus aligned, fraction, root, sum, and integral shapes |
| Mixed rich | GFM tables, code, math, footnotes, blockquotes, and nested lists |
| Attachment metadata | One distinct business Attachment per 100 messages, one shared 23-byte AssetObject, and one current occurrence per Attachment |
| Large message | Ten messages with five bounded messages of about 1.35 MB each |

Reader/import/export tiers are 398, 1,000, and 10,000 messages. System `.cr v4`
uses current-like (398), 2x (796), and 10x representative (3,980) tiers. The
10k tier is characterization, not the default supported-range promise.

## Reader budgets

The historical far-target Reader gate remains unchanged. Release D adds a
separate first-window capacity gate without weakening that history:

- frame interval p95: at most 34 ms;
- longest long task: at most 150 ms;
- five-second long-task total: at most 250 ms;
- mounted messages: at most 40 in the capacity first-window workload;
- mounted virtual blocks: at most 120;
- no page-level horizontal overflow;
- real reading movement may not reverse by more than 2 CSS pixels;
- no blank window or overlapping virtual rows.

The first-window bound is not substituted for the stricter settled far-target
bound in `reader-restoration.spec.ts`.

### Reading coordinates — measurement v4

The original thirty 120px wheel inputs and 34ms sample delay remain unchanged.
Direction is measured from a shared, still-connected real DOM block/article
relative to the Reader viewport, both on every animation frame and at every
wheel sample. Candidates are ranked by the previous reading line, not by a
favourable new delta. A reused ID after remount or version replacement does not
establish continuity. Missing visible/shared anchors are unknown and fail.
Neither settled/compensating flags nor a changed scrollHeight excuse a reverse.

Whole-turn reclamation can legitimately rebase raw scrollTop while retaining
the actual reading anchor. V4 retains all original raw wheel samples/reversal
records, adds every frame's raw coordinates and physical-anchor evidence, and
reports raw monotonicity separately. It also catches a real backwards movement
undone before the next wheel sample. The 2px tolerance is unchanged; no failed
frame, >=1s freeze or long task is discarded. Chronological frame intervals
and all long-task durations are preserved before a copy is sorted for p95.

This is a measurement correction, not a product scroll writer, pin, spacer,
longer reclamation delay or relaxed capacity budget. The identical single-file
harness is used on both historical baseline and candidate. Mounted synthetic
coordinate/negative controls supplement the original complete Linux workloads
and stability matrix; their deliberate quiet pause is not in the release
capacity workload. Older v3 diagnostic evidence remains unchanged and does not
prove that an unexplained cold long task has been fixed.

### Native failure evidence — additive v4

Ordinary, unprofiled measurements retain every native long-task start time and
duration, including the final observer drain. Native long-task support is a
required assertion: unsupported measurement must not pass as a fabricated zero.
The original150ms maximum and250ms total still apply without rounding or retries.

Optional native long-animation-frame evidence records script, render and
style/layout durations without enabling CDP CPU profiling. Unsupported observation/missing numeric
supplementary fields stay false/null, not invented zero browser cost. Projection
retains only same-origin `/_next/static/*.js` paths without query/fragment and
identifier-shaped function names; arbitrary URLs, inline text and event/container
identifiers are not persisted. All observed frames/scripts remain represented.
This is test-only evidence, not product telemetry or a proven151ms performance fix.
Mounted controls include deliberately slow native animation work, separate from
every original release wheel input and budget.

## Same-runner release gate

The candidate must pass every listed Reader assertion and unchanged budget.
The immutable historical baseline runs on the same runner with the same
measurement harness; its exact pass/failure result and telemetry are retained
as comparison evidence but do not veto a candidate that independently passes.
This keeps a pre-existing baseline correctness defect from preventing a
verified candidate repair from reaching artifact checks. Baseline checkout,
service startup, build, missing evidence or other harness/infrastructure
failures still fail the comparison workflow. Neither phase is skipped, and a
baseline assertion failure is not relabeled as a pass.

For an unexplained failed budget, manual Reading performance comparison accepts
an optional full lowercase `diagnostic_ref` SHA. It runs the same baseline and
that exact failed source through all nine cases in original order, adding per-cold-run CPU
profiles and browser metric snapshots. The artifact and payload explicitly say
**diagnostic only**. Profiling affects timing; no result from this opt-in run is
release acceptance or replaces the original failure.

The normal reusable workflow has no diagnostic input. Its actual original
baseline/candidate loop runs all nine cases unprofiled with every original
threshold/assertion; an ambient CPU profiling flag is cleared first. Only after
an ordinary primary candidate failure does a separate exact-source phase run
the full nine-case sequence/27 cold profiles once, using the same phase helper
and measurement harness. Its storage, gate and result are independent; even a
passing diagnostic leaves the primary failure and job failure intact. It is not
an acceptance retry, isolated10k shortcut, source substitution or quality reuse.
Manual exact-SHA diagnostics retain the original two phases/54 cold profiles,
without this additional replay.

The gate identity is set before diagnostic test listing. Failed primary and
supplementary phases retain their own exact client chunks for native offsets
and sampled stacks, not server bundles/environment. Diagnostic build/service
failure remains fail-closed. No profiling is installed in the product.

## Cache interpretation

The browser probe is installed only by Playwright and counts Rich Markdown
renderer invocations and math-bearing source units. It records no source text
and sends no telemetry. React memoization keeps mounted unchanged blocks stable;
unmounted blocks may parse again on revisit because no persistent generated-HTML
cache is part of the canonical contract. Revisit counts are therefore evaluated
together with frame, long-task, memory, and correctness budgets. KaTeX HTML is
never written to PostgreSQL.

## Capacity classes

- `NORMAL_SUPPORTED_RANGE`: 398-message representative workloads that pass all
  correctness and resource budgets.
- `LARGE_SUPPORTED_RANGE`: 1,000-message representative workloads that pass,
  while requiring more elapsed time than normal conversations.
- `CHARACTERIZED_ONLY_RANGE`: 10,000-message and 10x archive workloads. A pass
  proves bounded behavior in the measured environment, not a general SLA.
- `UNCHARACTERIZED_RANGE`: larger data, substantially larger attachments,
  highly concurrent exports, and few-message/multi-gigabyte sources.

`WARNING` means the workload remained correct and bounded but has limited
headroom or user-visible elapsed time. `FAILED` is reserved for correctness
failure, OOM/process death, unhealthy PostgreSQL/worker, unbounded memory/DOM,
or a frozen budget regression.

## Optimization and index gate

Product code changes require a reproducible budget failure, a localized root
cause, and before/after measurements from the same fixture and environment.
Large files, `.all()`, React renders, or sequential scans are not independently
sufficient reasons to refactor. A database index additionally requires a
high-frequency or critical query, meaningful budget contribution, an improved
measured plan, acceptable write/storage cost, and a rollback proposal. Release
D adds no migration unless that evidence is separately approved.

## Product invariants

Performance work must preserve canonical mutation revision handoff, Reader
position and navigation, full MathML and KaTeX safety, Attachment identity,
Offline package v2, Dexie v1 reading, artifact transaction safety, `.cr v4`
bytes/semantics, request-ID privacy, and cleanup protection.

Detailed Release D results are recorded in
[`PERFORMANCE_CHARACTERIZATION_REPORT_2026-08-14.md`](../evidence/PERFORMANCE_CHARACTERIZATION_REPORT_2026-08-14.md).

## Local body-retention regression — 2026-10-19

The [local import/export follow-up](../execution/OOM_IMPORT_EXPORT_FOLLOWUP_2026-10-19.md)
compares current source with exact baseline `f3b331a` on a small synthetic
129-message/three-version SQLite fixture. Weak references measure live body
entities and `tracemalloc` measures Python allocation; native PostgreSQL tests
separately exercise cursors/COPY and snapshot consistency.
This is a localized allocation/correctness regression, not a new capacity class,
RSS benchmark, Linux stack test or 2 GiB/60-minute acceptance. Smaller batches
can increase query/elapsed costs; the micro timings are not throughput promises.
No production workload, configuration or deployment was changed during those
local measurements. The repair later shipped in
[50f6de4](../execution/OOM_RELEASE_2026-10-19.md); deployment does not turn the
micro measurements into production capacity or long-load acceptance.

The [next continuation](../execution/OOM_SEARCH_GZIP_FOLLOWUP_2026-10-19.md)
separately measures attachment metadata and annotation-index retention against
its pre-continuation local snapshots. Gzip uses a bounded synthetic expansion
and zero/ample memory probes; rejection before decoding is not an induced OOM
or a Linux capacity result. Output equivalence and actual PostgreSQL
join/delete/rollback tests accompany the allocation results. No new capacity
class or throughput promise is inferred, and the 2 GiB/60-minute gate remains
unexecuted.
