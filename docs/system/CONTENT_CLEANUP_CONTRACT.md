# Content Cleanup Contract

## Noise rules and thinking summaries — 2026-10-23 (local only)

This section supersedes earlier source-deleting thinking cleanup and broad
display heuristics. Release is authorized but not yet accepted. No rule is removed solely
because of its name or usage frequency.

- Imports (JSON, Markdown and paired exports) retain complete canonical source.
  The legacy automatic-clean job counts assistant messages but does not rewrite
  text, create versions or restore previously deleted summaries. Existing
  version history remains the owner's recovery path.
- Reader, Share and Offline use the same display-only opening-summary detector.
  A duration marker is required, with at most 80 lines / 8,000 Unicode code
  points of known trace prefix. Ordinary prose, answer headings and code stop
  detection; a bare `Reasoning:` label or a duration later in normal prose is
  insufficient. LF/CRLF source positions and a same-paragraph answer are retained.
  Historical `collapsed_by_default` flags alone never authorize folding.
  Source editing still shows the full text. Folded blocks retain real DOM
  anchors; explicit navigation reveals the disclosure before alignment.
- `thinking-summary-v1` is disabled by default **only without a personal
  preference**. Server rule listings and scan admission use the same effective
  state. An explicitly saved enabled preference remains enabled; toggling the
  rule affects new scans, not pinned revisions, old choices or historical text.
- Visible cite/turn tokens require whole-word boundaries, including trailing
  reference characters and underscores. Exporter footers must begin on a line
  and end the message, allowing trailing whitespace and LF/CRLF separators.
  Summary candidates use exact original offsets rather than searching a
  newline-normalized copy.
- Normalized source-envelope duplicates and shifted fuzzy duplicates collapse
  to one candidate. Fuzzy anchors account for edit displacement and apply
  boundaries before choosing the best length. Approximate, unknown and
  explanatory/example hits remain visible as unselected `PROTECTED`, requiring
  the existing source-bound confirmation. They are not silently suppressed or
  bulk-selected as ordinary matches. `uncertain_or_example` is distinct from
  `markdown_code_link_or_math`; old/forged choices cannot bypass validation.
  Fence closers handle CRLF; escaped ticks and unclosed inline code cannot
  manufacture a protected span across a fence.
- Editing a personal literal preserves its saved role filter, including
  explicit all-role `null`. The edit entry is available for an existing rule
  even when its normalized source match exceeds the new-literal length limit.
  Text remains literal, never regex. Short text and anywhere/all-role drafts
  show risk notes before saving, without adding another review state.
- Trials retain raw hit counts/samples and reuse scanner precedence. Additive
  `covered_by_other_rule` and `suppressed_by_exception` counts/sample flags
  explain why a raw hit will not become a candidate. Exceptions apply to the
  unchanged entitled revision/configuration, not a newly changed match config.
  Trials remain bounded and read-only; they do not seed rules or persist source.

There is no new migration, offline package format or Dexie version. The source
Alembic head remains `20261022_0053`; package v1/v2/v3 readers and existing local
data are retained. See [verification and limitations](../testing.md#noise-rules-and-thinking-summaries--2026-10-23-local-only).

## Current protected-review contract — released 2026-10-19

Source `f3b331a` adds a protected-match review flow without changing
the rule language or making deletion automatic. At that release the single
Alembic head was `20261017_0052`; it adds nullable
`content_cleanup_occurrences.protection_review`. Existing rows remain `NULL`,
no old selection is backfilled as consent, and message/import data is not
rewritten. Migration/data/runtime acceptance and the consent-revoking rollback
boundary are in the [release record](../execution/FEATURE_RELEASE_2026-10-19.md).

Candidate responses expose the pinned detector/rule revision, actual matcher
settings, evidence and protection reasons. Built-in explanations are
human-readable; personal literal rules continue to use the existing exact,
normalized and bounded-approximate modes rather than arbitrary regex.

`POST /api/content-cleanup/scans/{scan_id}/protection-preview` creates a
short-lived (default ten-minute) signed confirmation preview for an explicit
rule/group and filter scope. It returns authoritative total/protected counts,
protected-type summaries, a paged sample and a token bound to the scan,
candidate identity, rule revision, message version/source fingerprint and
original ranges. An unreviewed protected candidate requires this token before
DELETE; a still-valid recorded review can be reused within the same scan.
Old clients cannot create consent. Range edits, preview and apply include the same
binding, so an old token cannot authorize a changed source, widened scope,
rescan or changed candidate set. Confirmation records risk metadata only and
does not copy full message text.

Bulk review provides ordinary-select, keep-all and explicit
“include protected” actions. A protected group is confirmed once for the
current scan and explicit filter scope; the confirmation only saves pending
decisions and does not mutate source. The UI combines checkbox, state text,
row tint and exact deletion-fragment marks. Cross-page totals come from the
server, and states distinguish kept, pending, protected-awaiting-confirmation,
confirmed-protected, saving, failed, stale/conflict and applied.

Changing a personal rule follows view → edit draft → bounded trial → save →
rescan. A rescan keeps the original logical conversation/selection scope,
creates a new scan, defaults ordinary candidates to KEEP and protected ones to
unselected PROTECTED, and leaves the old
scan and choices intact. `/comparison` associates only an authorized rescan
pair and compares stable candidate identities/rule revisions; changed source
is reported separately rather than guessed as a rule delta. Selection and
protection confirmation never migrate to the new scan.

The scanner now consumes full message bodies one at a time after bounded ID
batches; it does not retain a batch-sized list of complete bodies. Candidate
metadata and existing cursor/offset/commit semantics remain unchanged. This
reduces avoidable scan memory but is not a production OOM proof. All changes
in this overlay are local and were not sent to CI, pushed or deployed.

### Per-message normalization reuse — 2026-10-18 (local only)

Within one message scan or preview/apply validation, normalized literals share
at most two source shadows (case-sensitive and case-insensitive). The source
protection index is built lazily on the first hit and reused. A context cannot
be used for another source object and is released before the next message;
there is no process-global or cross-conversation text cache. Raw exact matching
does not build a normalized shadow.

Local construction correction (2026-10-26; not submitted): code protection
uses a forward-only cursor over the original disjoint block ranges. Previously
emitted inline spans precede the next opener, while recognized block starts
bound its closing search; neither requires rescanning all accumulated ranges
per delimiter. This changes construction work, not matching, source offsets,
protected-review consent or per-message/request lifetime.

The same context now lazily builds one source-coordinate index for explanatory
examples, named fields and table pipes, reused across rules and case profiles.
It does not copy or regex-scan a complete line/prefix for every hit. Keyword
eligibility retains overlapping keywords, arbitrary non-LF whitespace, the
optional delimiter and the original 100-character tail. Named-field eligibility
starts after the separator; table checks include the candidate's complete
starting through ending source lines. LF/CRLF and source offsets are unchanged.
Code protection and explanatory uncertainty retain their separate evidence
codes even when both apply. This is the same conservative heuristic, not a new
table parser or classification policy. Compact coordinate arrays and merged
eligibility intervals still grow with the current input; no global text cache,
size-independent memory bound or production latency guarantee is introduced.
Keyword scanning first checks the possible initial characters under the same
Unicode `IGNORECASE` policy before testing the complete alternatives. Both
assertions remain zero-width, so overlapping captures and original source
coordinates are unchanged; no casefolded or normalized body copy is used.

Inline-link attributes also reuse source-coordinate title-closer arrays and
closing-tail results within one protection build, including failed tails.
Repeated incomplete titles therefore do not repeatedly walk the same title
body or shared whitespace tail in the covered work-budget cases. These
structures are lazy and source-local, not a global cache or a universal
complexity/memory guarantee.

Source-coordinate pairs in the cleanup shadow use compact unsigned arrays
instead of one Python tuple/int pair per output character. Unicode NFKC,
casefold, whitespace collapse, original source envelopes and protected-range
decisions remain unchanged. This bounds retention by the current message,
not by message size independently. Two case profiles can still cost more than
one; allocation measurements are not an RSS or OOM guarantee.
See [stability measurements and limitations](../execution/IMPORT_STABILITY_2026-10-18.md).

Candidate-page reads also project scan/rule/message metadata without hydrating
the full `MessageVersion` entity (`plain_text` plus rendered `blocks`). They
fetch only `display_text`, once for each adjacent source version in the
bounded page; protection-set preview and filtered decisions use ID-only
cursors and fetch each version text once per operation. Apply/preview still
revalidates immutable source identity and exact offsets. This bounds duplicate
body/blocks materialization; it does not bound a single source or the rendered
response independently of its input size.

Content cleanup is a review workflow, not an automatic deletion facility. Its primary entry is the Markdown Source Editor: the owner selects persisted source text, chooses **Clean noise**, and reviews the exact selection in a central dialog. The same deterministic rule registry and scan engine serve this source-selection workflow and low-priority post-import scans.

## Rules

Rules have immutable revisions. Built-in rules reference versioned detector identifiers; user rules contain an explicit literal value, optional case-sensitivity, canonical role filter, match mode and boundary mode. User match modes are raw exact, NFKC/case/whitespace normalized, and bounded approximate. Boundary modes are anywhere, whole line and block end. Approximate matching is anchored and edit-bounded; arbitrary regular expressions, scripts, cross-message matching and LLM classification are not supported. Rule values are business configuration and must not be emitted to logs or documentation. The cleanup dialog owns the rule-library entry. Built-ins can be inspected or disabled; user literal rules can also be removed from the personal list while retaining acquired versions. Deleting a rule does not rewrite existing MessageVersion history.

Literal `match_value` preserves intentional leading/trailing whitespace through
configuration identity, trial, save and rescan; only the display name is trimmed.
Empty/all-whitespace values are rejected. Normalized/approximate modes still
apply their explicit matching normalization; preserving the configured string
does not make them raw-exact modes or rewrite existing saved revisions.
The bounded-distance helper keeps two diagonal-band rows and rejects an
already-failed prefix without traversing the remaining candidate. Its internal
empty-string operands obey the bounded distance; public matching still requires
nonempty candidates. This is an implementation/work reduction, not broader
matching or weaker protection/confirmation requirements.

Trial samples remain bounded at ten total and three per message, interleaved
across sampled messages. Each sample includes actual `match_mode` and
`evidence_codes`; the editor distinguishes raw exact, normalized exact and
bounded approximate while retaining protection/exception/other-rule context.
These are bounded examples, not an exhaustive or statistically representative
false-positive estimate. Approximate/uncertain candidates remain protected.

Local correction (2026-10-26; not submitted or deployed): reserve a sample for
each of the first ten matching messages in stable scan order before adding
repeat examples. Earlier messages cannot fill the output cap with repeats
before those messages receive their first example. Internally at most thirty
examples are retained; output still caps at ten, and hit counts still include
all scanned messages, including those beyond the sample cap.

## Detection and review

Detection is layered rather than a single global regular expression. Built-in syntax noise first uses exact structural grammar. Known short syntax tokens may then use NFKC normalization or at most one edit only when an exact citation-reference grammar anchors the candidate. User literals use their selected exact, normalized or bounded-approximate mode. Approximate scanning does not compare arbitrary full message windows and has bounded anchors, length and edit distance.

Each occurrence records detector version, match mode and evidence codes in addition to its location. Ordinary candidates default to `KEEP`; protected Markdown ranges default to unselected `PROTECTED`. In the released 0052 flow above, protected candidates may be selected only after explicit version-bound risk confirmation; older clients without confirmation still keep them protected. Explicit decisions persist immediately and record their save time. Rules never modify source while scanning. Normal fields, tables and syntax examples do not become noise merely by containing marker keywords. Unknown and approximate markers remain suggestions requiring confirmation.

Local correction (2026-10-26; not submitted or deployed): a same-length
backtick run closes inline code even after a backslash, because backslashes
inside code are literal. Opening backticks outside code still obey escape
parity. Adjacent code spans remain separately protected, while ordinary text
after a closed span remains actionable. Trial, scan, filtered selection,
preview and apply share this protection boundary; legacy choices without
stored protection evidence still require fresh source-based confirmation.
Fences following explicit list/blockquote prefixes are also recognized,
including combined containers, longer same-character closing runs, tabs
and LF/CRLF. A closer must have only trailing whitespace; an unclosed fence
stops on leaving its opening container. Expanded tabs classify lines only:
all match/deletion offsets still refer to unchanged original source.
Continuation lines retain the relevant list/quote context, so fence and
four-column code indentation are relative to their container, not the page.
Mixed space/Tab indentation uses four-column tab stops. Indentation alone
cannot interrupt an ordinary paragraph; headings, blank lines and existing
code boundaries remain distinct. A blank list line may omit list indentation
but cannot preserve a nested quote without its `>` marker.
Inline backtick pairs are bounded by these recognized blocks: blank separators,
headings/thematic breaks, newly opened list/quote containers and block code
cannot supply a closer for an earlier unmatched run. Ordinary soft line breaks
and lazy continuation within the same paragraph still allow multiline code.
This prevents an unmatched earlier run from hiding prose or stealing the opener
of a later independent code span; backslash and original-offset rules remain.
An empty new list item cannot interrupt a paragraph while its parents still
match; its marker stays literal inside valid multiline code or definition
labels/titles. Bare markers are nevertheless real empty items at a block
boundary or after parent exit, including sibling items. Empty items have a
one-space continuation indent after the marker regardless of trailing padding.
An initially empty item may take content on its very next line, but cannot
resume after an additional blank line. Only that item exits: matching outer
quote/list parents remain. Nonempty items retain their existing blank-line
continuation behavior. Otherwise a later root/parent fence or HTML block could
be misclassified, exposing real code or protecting subsequent ordinary prose.
Setext underlines and thematic breaks retain precedence; these are not
reclassified as harmless empty markers. Tabs are expanded only for deciding
line/container boundaries, never for stored match or deletion offsets.
This is bounded block recognition, not a complete Markdown parser.
Recognized GFM tables give every cell and row a separate inline scope.
Unescaped pipes split cells even inside backtick-looking source; odd-backslash
escaped pipes remain within their cell. Neither code/link delimiters nor literal
URLs can consume a neighboring cell or row. Valid header/delimiter cell counts
and container prefixes distinguish tables from ordinary multiline paragraphs;
recognized table headers also interrupt continued reference definitions.
Real code/URLs remain protected, and the independent conservative field/table
context policy is unchanged: removing a false code range does not necessarily
make a multi-pipe or field-looking candidate ordinary. This remains bounded
recognition, not complete GFM conformance.
Reference-label protection also follows successful GFM resolver order for
full/collapsed/shortcut references and images: raw identifiers are normalized
without entity-decoding or unescaping, valid inline resources take precedence,
and consumed tails are not registered a second time. Recognized definitions
own their inert content before inline scanning, including nonblank continued
labels, next-line destinations and multiline titles. Container markers are
removed only for identifier normalization, never from original source offsets.
Lazy list/quote continuations are accepted; blank lines and interrupting blocks
stop them. A continuation retains only the parents whose actual prefixes
matched; an omitted inner marker cannot discard a valid outer prefix. With
all parents present, the existing paragraph rule allows non-one ordered
markers as text. After parent exit, a fresh block can interrupt the lazy
continuation even when its ordered list starts above one. A failed next-line
title retains a preceding valid destination-only
definition without consuming the failed title as definition syntax. This is
bounded recognition, not full reference-definition grammar.
Unresolved reference-like
text retains the existing conservative protection policy without being treated
as an actual atomic link node. See the
[dated parser comparison and limits](../execution/ux-audit-noise-matching-2026-10-25.md#33-gfm-table-inline-scope-boundaries--2026-10-26).
Inline-link destinations now distinguish balanced raw URL parentheses,
angle-delimited URLs and quoted/parenthesized titles. Parentheses inside
angle URLs or quoted titles cannot truncate protection or consume following
ordinary prose. Valid attribute whitespace and multiline titles/destinations
can continue inside the recognized inline block, including continued quote
prefixes; new blocks cannot lend a closing delimiter. Link-looking `](` inside
code/math cannot open protection beyond that literal range. Original LF/CRLF
and Unicode offsets are retained. This protects attributes, not every regular
visible link label. Existing attachment/reference-label policy is unchanged.
An actual active label closing in the source-ordered inline scan now claims
its complete destination/title before title backticks or dollars can open a
literal node into following prose. Earlier real code/math still owns fake
link syntax inside it. Reference resolution uses the same source identifier
rules in both ownership and final link-protection passes.
Attributes require a matching, unescaped and still-active link/image label in
the same recognized block. A forward bracket stack ignores delimiters inside
recognized code/math/autolink ranges and consumes closed labels; an orphan
`](` alone cannot protect ordinary text. Completing an inline link invalidates earlier link labels via
a generation counter, without repeatedly walking the stack; image labels may
still contain links, and links may contain images. Original-source escape
parity and valid multiline labels are retained.
Malformed/incomplete attributes with a real active label retain the prior
conservative same-line fallback, bounded by the current table cell when present.
Defined full/collapsed/shortcut references
resolve within labels before deciding whether an enclosing link label is valid;
definition-like text inside recognized literal spans does not define a reference.

GFM literal `http(s)`, `www` and email protection distinguishes micromark's tokenizer from
mdast's later text-node transform. Plain or unfinished brackets can still
contain rendered links with no node positions; missing coordinates are not
evidence that a URL is ordinary text. Actual inline link/image regions exclude
their visible labels from this URL recognition. Bracket context resets at the
recognized block boundaries, and brackets consumed inside a literal URL cannot
suppress a following URL. Scheme matching uses ASCII case-insensitivity;
tokenizer and text fallback retain their different domain and trailing-
punctuation rules. Raw email recognition takes priority over a `www` prefix;
failed email recognition still allows a later URL head. Literal `www` paths
own their backticks before code scanning, while earlier code/math/HTML keeps
ownership. The decoded text transform recognizes URLs before emails, consumes
accepted addresses once and cannot reuse an earlier email's local part.
A per-token suffix table, parenthesis counts and operation-local failed-domain
reuse avoid the reproduced repeated prefix/tail scans; they are not a universal
complexity or memory guarantee.

Fallback text tokens are decoded as CommonMark text before boundary decisions:
ASCII punctuation escapes, semicolon-terminated named references and bounded
numeric references retain original-source end coordinates. Unknown references,
missing semicolons and non-punctuation escapes stay literal. Numeric control/
noncharacter replacement follows micromark, not `html.unescape`; no NFKC or
canonical-source rewrite occurs. A kept decoded character maps to its complete
raw escape/entity, including multi-code-point named references. Literal `<`
inside ordinary fallback text is not itself a token terminator. Decoded token
provenance is operation-local and reused across invalid heads sharing a token.
Recognition runs on the decoded protocol and its preceding decoded character,
not just a raw `http(s)` head: encoded letters, colon/slashes and escaped
punctuation can form a link, while a preceding entity decoding to a letter can
prevent a fallback link. Source-level tokenizer recognition remains distinct.
Recognized inline HTML tags, comments, declarations, CDATA and processing
instructions partition text even when displayed visibly and inertly. Their
attributes cannot supply fallback URLs; malformed or escaped tag-looking text
and entity-decoded `<` remain ordinary text. HTML recognition does not itself
add protected noise ranges. Forward closer reuse avoids repeated tail searches
on the measured incomplete-quote/comment inputs.

Source-level URLs, inline HTML openers and backticks compete in source order.
An earlier code span owns its closing ticks even if it contains a URL or
tag-looking text; ticks already consumed by an earlier URL or valid HTML node
cannot open a code span into following prose. HTML is recognized lazily in
source order, not pre-masked across an earlier code span: a fake tag inside code
cannot hide a later real tag. Invalid/escaped tag-looking text retains normal
backtick behavior. A backslash consumed by an earlier URL cannot escape the
next node's `<`. Both phases reuse the same inline-HTML grammar. The later text
fallback cannot consume an already recognized code/math/link node or another
block. These corrections close the five reproduced tail/code-order probes.

Literal-autolink fallback first checks necessary source origins, both per
message and per token. ASCII `/` can come from a literal/escaped slash, `&sol;`,
or a length-valid decimal/hexadecimal reference to U+002F; email may instead
have a literal or valid encoded `@`, and `www` may have literal or valid encoded
ASCII letters and a dot. Only when none of these necessary origins is possible
is decoding/provenance skipped; other code/math/link protection still runs.
Slash-free ordinary entity text without an email/`www` origin still skips it.
This is not NFKC or recursive entity decoding, and an eligible origin alone
does not prove a link.

HTML-flow bodies exclude internal Markdown recognition **and are protected**
when the application displays them as literal code fallback. Inline HTML still
only partitions text; visible ordinary inline tag text is not blanket protected.
The installed grammar's raw tags, comments, processing
instructions, declarations, CDATA, known block names and complete generic tags
have distinct starts/terminators; generic tags cannot interrupt a paragraph.
Explicit terminators own their whole closing line; known/generic blocks end at
a blank line, and container exit ends a nested block. Inline HTML also cannot
supply fake code/math/link/reference syntax. Markdown resumes after its actual
boundary, while existing global attachment/asset safeguards remain protected.
Earlier code and dollar-math flow own HTML-looking lines; an unclosed math flow
retains protection through EOF or container exit. LF/CRLF and source offsets
remain unchanged. A conservatively recognized simple supported ChatGPT
box-layout projection is exempt from literal-flow protection so its regular
text can still match. Unsupported attributes, malformed/ambiguous markup,
code/indentation and large inputs retain protection rather than guessing the
frontend projection. Numeric attributes and keyword case matching use ASCII
semantics; a tag overlapping other protected syntax makes the profile ambiguous
rather than silently disappearing from profile validation. This is a bounded
subset, not a second full HTML parser or complete rich-layout equivalence.

Inline dollar math now pairs **equal-width complete dollar runs** only inside
the current recognized inline scope (including individual table cells/rows).
Shorter inner runs remain math content. A valid single-dollar pair can span
soft newlines in one paragraph; a failed opener cannot borrow a closer from a
heading, another table cell/row or another block and steal later code. Inline
LaTeX-delimiter recognition is also scope-bounded; standalone escaped display
brackets can span paragraph breaks when they do not overlap protected syntax.
Standalone bare bracket display pairs containing a recognized LaTeX command
are protected unless overlapping earlier code/HTML/link protection; ordinary bracketed
prose is not promoted to math. Other AI-adapter recovery forms are not fully
mirrored, and conservative currency/legacy math policies are unchanged.

The small source fixture in `scripts/ux/fixtures/noise-renderer-protection.json`
is independently checked by the actual app plugin/projection SSR test and the
API detector test, with LF/CRLF and unchanged-source offset assertions.
Normal batch selection, preview/apply, legacy `KEEP` refresh and forged
`DELETE` revalidation preserve the protected source. See the
[review-fix checkpoint and limits](../execution/ux-audit-noise-matching-2026-10-25.md#37-review-fixes-and-application-renderer-contract--2026-10-27).

The reproduced emphasis fallback-URL probe is now corrected as well. Resolved
`*`/`_` emphasis/strong markers partition fallback text but do not themselves
protect noise. Raw-source flanking, underscore intraword restrictions,
rule-of-three matching, partially consumed runs and original-source escape
parity determine which markers actually resolve; unmatched or entity-encoded
markers remain literal. Source-level URLs, link/image labels, code, math and
HTML already own their contents, which cannot supply external pairing markers.
Valid emphasis can still surround atomic inline nodes within the same block.
An operation-local opener index avoids repeated searches through failed runs.
Ordinary text immediately after a real closer is no longer swallowed by the
preceding fallback URL. This does not rewrite canonical source or an existing
scan snapshot; rescanning uses the corrected classification.

Single/double tilde strikethrough now also partitions fallback text, using
raw-source flanking and equal valid run widths; unescaped runs of three or more
remain literal. Escaping consumes only the first tilde in a run. The first
successfully tokenized delimiter kind selects the outer resolver order, even
when neither opening nor closing is allowed. Visible actual inline link/image
labels can register this order but cannot pair with outside delimiters; their
code/math/HTML and attributes cannot register it. Real container prefixes
(including star bullets and tab-expanded indentation) are not inline attention.
First-pass groups are atomic in their parent context. An operation-local,
nonrecursive second pass can resolve within or around them without crossing
their edges. Matched tilde markers, like emphasis markers, are text boundaries,
not automatically protected noise. Existing confirmation and rescan semantics
remain unchanged.

This remains bounded recognition, not a complete GFM parser: full-reference
resolver order and retained GFM literal email/`www` probes are corrected locally.
The retained multiline-definition probes and standard CommonMark angle-email/
URI probes are also corrected. Recognized angle autolinks own their delimiters
and enclosed backticks in source order; a preceding code/math node still wins.
Single-domain emails use the distinct angle-email grammar, not the GFM
literal-email domain rules. These covered probes do not establish complete
angle-autolink or mixed-extension equivalence.
Physical-line code/math protection also conservatively includes container-prefix/newline
positions absent from renderer node intervals; marker/whitespace-only rules
can therefore differ. Complete autolink/reference-definition parsing and
arbitrary mixed extensions are not proven. The latest interval oracle combines
native token/render spans with explicit existing reference and whole-attachment
safeguards; policy extras are not claimed as pure DOM/AST equivalence.
See the
[current limitation](KNOWN_ISSUES_AND_UNCERTAINTIES.md#current-verification-boundaries--2026-10-26)
and [dated regression evidence](../execution/ux-audit-noise-matching-2026-10-25.md).

The review workspace groups by rule and conversation, uses a group-list/detail flow on small screens, and supports selected-only filtering. Ordinary filtered bulk selection covers all matching pages, excluding protected and conflicted rows. The separate include-protected action requires the local confirmation flow above; conflicts remain excluded. Full before/after text is paged by message; the apply confirmation names conversation, message and fragment counts. A version/selection-bound preview token rejects changes made after preview. Legacy apply callers remain compatible, but cannot delete candidates without a recorded explicit decision and required protection review.

## Editable candidate ranges (local source, 2026-10-15)

This completes the [range-editing design](../execution/ux-audit-noise-range-editing-2026-10-15.md);
the earlier bulk-only batch's source-editor deferral is superseded. Review still
defaults to KEEP and supports zero, one or many selected candidates. **Adjust
deletion ranges** narrows an original scanned match to 1–20 absolute Unicode
code-point intervals. Intervals must be ordered, nonempty, non-overlapping and
inside the original candidate. The original detector bounds, version, fingerprint
and evidence remain unchanged; widening or rewriting belongs to the source editor.

Occurrence responses add nullable `reviewed_ranges` and `edit_token`. NULL means
the original full candidate, including legacy choices. Owner-scoped GET of one
occurrence is read-only. PUT of its `removal-ranges` requires the current
`base_edit_token` and explicit `ranges` (null restores full bounds), locks the
READY scan and validates current source, lifecycle, detector and protection.
Success saves the ranges and DELETE choice, not a canonical version. Bulk or
individual KEEP/DELETE preserves those ranges.

Preview tokens bind the refinements. Preview and apply expand the same validated
ranges; corrupt stored ranges conflict without changing the message. Summary
fragments count deletion intervals; selected/applied counts still count candidates.
Existing explicit-consent, nonempty-message, overlap and message-write guards
remain. No rule is learned or changed by adjusting this review.

The editor retains its draft after unconfirmed writes and blocks another save
until a read-only GET. A matching current DELETE choice permits returning with
that state, not a claim that the failed request caused it. A different current
choice requires explicit adoption as the new base; changed source requires rescan.
Unmount/account change retires callbacks. Source selection maps native textarea
LF/UTF-16 offsets back to canonical CRLF/Unicode offsets.

The bulk saving overlay covers only current actionable KEEP/DELETE rows until
the write is acknowledged. Confirmed writes update the scan count immediately;
metadata refresh does not keep the write lease or block a fresh authoritative
preview. Candidate editing remains disabled while its page is refreshing or
failed. Native checked state, selected tint and a linked state description
supplement—not replace—one another; pending choices are not called confirmed.

Candidate display follow-up (local verification 2026-10-16): selected refined
matches mark/strike only their exact removal intervals; retained words remain
plain in both summary and expanded context. A shared validated Unicode split
also produces retained text. Invalid refinements display plain source and
adjust/rescan guidance, never an invented whole-candidate deletion. Unselected
suggestions retain the original full-match highlight without deletion styling.
Completed rows are labelled completed even though their pre-cleanup version is
now stale; no misleading rescan warning or pending check is projected onto them.
These display rules add no API, migration or canonical source changes.

Migration `20261015_0051` adds nullable JSON without a source rewrite or backfill.
It is the single source head. Exact-source CI 38902167421 (`aea13fe`) now passes
the full PostgreSQL 16 suite, including concurrent range saves and safe downgrade;
the dedicated mobile/desktop browser cases pass native range selection,
checkbox off/on preservation, exact markers, preview and canonical apply.
Production accepted `aea13fe`/0051 on 2026-10-16 after the verified original
backup, authorized non-deleting orphan isolation and all stopped-writer/runtime
gates. Every old database column is preserved and existing reviewed ranges remain
NULL. The pre-existing local database was not upgraded. See the
[accepted release](../execution/UX_RELEASE_2026-10-16.md#accepted-low-memory-deployment).
Downgrade revokes narrowed DELETE choices to KEEP before dropping the column,
so old code cannot silently expand consent. Never run the old API against
narrowed choices in the new schema. See [deployment boundary](../deployment.md#rollback-across-0051).
SQLite/Unicode checks do not prove PostgreSQL locks, migration execution, browser
interaction or assistive-technology acceptance.

## Review recovery (local, 2026-10-07)

### Validation work reuse (local, 2026-10-08)

Decision batches and candidate pages reuse source fingerprints/protected-region
analysis only within that operation. Preview/apply validate each admitted rule
revision once per message, then check individual offsets against its matching
ranges. Source binding, explicit consent, role filters and protected content
remain mandatory. Validation contexts never persist or cross source/role/request
boundaries. Protected intervals support indexed overlap lookup. Applied source is
assembled in one pass from retained pieces; version publication remains unchanged.
This reduces repeated detector work, not the number of reviewed candidates or
the scope of checks. No migration or public response change is introduced.

### Literal matching follow-up (local, 2026-10-17)

Valid approximate literals may shrink below six code points after whitespace
normalization. Their normalized-exact candidates remain available for explicit
review; only fuzzy matching is disabled below that normalized threshold.
Rule admission, immutable identity/revisions and KEEP/PROTECTED defaults remain
unchanged. Boundary checks use positional whitespace matching and bounded
256-character prefix-search windows, not per-candidate source slices. Existing
Unicode whitespace, LF line boundaries and absolute source offsets are retained.
This work is not deployed.

### Unicode normalization follow-up (local, 2026-10-17)

The [subsequent repair](../execution/NOISE_UNICODE_NORMALIZATION_2026-10-17.md)
resolves the earlier per-code-point NFKC misses. Normalized/approximate user
literals now use full NFKC, optional casefold, then Unicode whitespace collapse.
Canonical ordering and composition span characters, including Hangul and
zero-combining-class composition. Raw exact matching is unchanged.

`cleanup_normalization.py` maps decomposition atoms back to original Python
code-point offsets; already-NFKC text uses direct provenance. Non-starters are
stably bucketed by their bounded combining class before standard-library NFC.
Compact source-origin storage avoids a second full source decomposition.
The raw range is the **smallest contiguous envelope** of all contributing
atoms, not necessarily a monotonic first/last mapping. It can include an
intervening mark not present in a partial normalized literal. This is not a
grapheme editor: the complete original envelope is shown for review, defaults
to KEEP/PROTECTED, and its original subranges may be explicitly refined.
Protection applies to the whole envelope. Only confirmed raw intervals are
removed; retained text, CRLF and protected decomposed text are never normalized.
The local #36 monotonic-endpoint shortcut is withdrawn: its per-character
tracking increased sparse whole-detection cost. Compact provenance storage
and the full min/max envelope scan remain; a lookup-only speedup is not a
whole-scan performance guarantee.

Old choices retain their exact stored bounds. If a pre-repair candidate no
longer matches those bounds, preview/apply conflict rather than silently widen
consent. Rule identities/revisions, matcher profile, APIs and schema remain
unchanged; no scan or source backfill occurs. The implementation uses the
runtime Unicode database; the local differential record is Unicode 14.0.0,
not an external conformance corpus or a future-version guarantee. Full
provenance uses linear intermediate storage and is costlier than the incorrect
per-code-point implementation on compatibility/combining input; it is not a
service memory limit or OOM guarantee. This repair is not deployed.

### Source identity and concurrent editing (local, 2026-10-08)

Candidates store SHA-256 of the exact UTF-8 source in `source_content_hash`.
Canonical content hashes normalize whitespace and cannot bind source offsets.
Version ID alone is insufficient because explicit `replace_current` keeps that
ID while changing source. Candidate display, decisions, exception learning and
apply all reject mismatched/unknown source fingerprints. Existing conflict/rescan
controls handle these cases; scan choices never grant consent over changed text.

Preview tokens include exact selected-source fingerprints, alongside selection,
version and lifecycle data. A source change while preparing the preview returns
409; a previous token also fails after same-ID or whitespace-only replacement.
The scan lock continues to serialize decisions and apply. Cleanup locks affected
messages in ID order before writing any message in a conversation. The shared
version writer checks ID, canonical hash, deletion and exact source again under
the message lock; concurrent edits cannot silently overwrite cleanup or vice versa.
Replacement, version selection and deletion use the same write guard. Version
ancestry remains independent: restoring historical content still creates a valid
new version based on the selected historical version.

Migration `20261008_0050` follows 0049. It adds the nullable source fingerprint and
backfills only targets whose conversation revision and current message version
still match the scan. It streams one source body at a time, without new extensions
or persisted source copies. Unknown legacy sources remain readable and require
rescanning; their choices and canonical text are not silently rewritten. Downgrade
removes only this column. The dated source-safety record owns its local migration
and API evidence. Production is now 0051 (see `PROJECT_STATE.md`); the later
0051 change above passed exact-source CI and was deployed on 2026-10-16.

### Unconfirmed selection writes (local, browser acceptance pending)

Individual and filtered KEEP/DELETE writes accept an abort signal and share the
20-second cleanup request deadline. The review aborts owned requests on unmount
and ignores late account-generation callbacks. A failed/unconfirmed save leaves
the last rendered choices non-actionable: further decisions, preview and rescan
pause until an explicit read of server state. The footer labels counts as needing
checking rather than presenting a stale count as confirmed.

Reload saved choices reads the scan, current candidate page and group page; it
does not resend PATCH or infer whether the earlier request caused the state.
Selected-only deselection can shrink pagination, so recovery fetches the valid
last page before publishing the new view. Failed reads keep recovery available;
successful reads show actual saved decisions and allow deliberate continuation.
Cache writes retain the filter/search keys used by the read. Closing still leaves
server decisions intact. This adds no API fields, migration or automatic replay.
Batch 26 browser acceptance remains pending; see its dated execution record.

### Scan execution and cancellation (local, 2026-10-08)

`BackgroundJob` owns execution state; a scan keeps its partial scanner cursor and
results. Reads project QUEUED/SCANNING/FAILED/CANCELLED from the bound job after
checking owner, type and payload scan identity. READY/APPLYING remain review
states. `background_job_status` is additive; worker errors now reach the review
even when its stored cursor still says QUEUED or SCANNING. No migration is needed.

The local supervised follow-up (2026-11-13, not deployed) also projects optional
`execution_state`, `business_progress_at` and `stop_requested_at` from the matching
active control attempt. A scan/job may remain SCANNING/processing while execution
is independently stopping, including while both canonical rows are locked.
The projection does not write a stop request, rewrite those rows or change the
existing apply-lease recovery. Task and scan reads share the same fixed fields.

The existing owner-scoped task cancel endpoint accepts `content_noise_scan`.
Queued cancellation is immediate; processing becomes cancelling and stops at the
current chunk boundary on the compatibility path. Under supervision, stopping
is recorded independently and canonical processing may remain until the executor
exits and its outcome is reconciled. The scan shows stopping/check-only immediately;
failed checks retain that action, and replacing the cancel control restores lost
keyboard focus to a real available control. A disabled-but-connected check can
lose focus too: the stable row anchor restores its own available action, then
the row's progress action, without stealing a destination the user chose during
the read. Independent stopping keeps the read-only check; a confirmed legacy
cancelling state returns to the ordinary progress action rather than retaining
a redundant check. Neither transition repeats the cancellation POST. It does
not offer another cancel while an acknowledged independent stop is pending.
Both chunk requeue and final result publication require
the job still to be processing. Losing that conditional update rolls back the
chunk, without undoing earlier partial chunks or changing canonical content.
Partial results remain non-READY and cannot be applied. A completed publication
can win the race, in which case cancellation cannot claim success. Existing stale
worker recovery finalizes cancelling jobs. Failed/cancelled cursors do not satisfy
new-scan deduplication; an explicit rescan creates a fresh review.

Task Center separates waiting/scanning/stopping under In progress, execution
failures under Failed and recent cancellations under Cancelled. Detail uses a
compact progress/result view, actual scanned counts and cancellation/recovery
beside the task. Acknowledged changes update caches before refresh; unknown
responses offer a bounded read-only task check and deliberate retry. Unmount and
account-generation guards reject late updates. Focus follows a removed control
or a moved task row only when it was lost, preserving deliberate navigation.

Cancellation never cancels an already committed import. Its completion entry
keeps the imported conversation available and identifies the stopped follow-up.
Cancelled rows use the existing terminal-result visibility window; an explicit
scan or latest-import scan remains readable after that window. Ending a cancelled
review uses the existing dismissal receipt, not a second deletion mechanism.

### Empty results and dismissal (local, 2026-10-08)

READY scans with zero occurrences remain viewable from import completion. Task
Center lists them under Completed only while their committed BackgroundJob is in
the existing active-result retention window. They do not create a sidebar reminder
or Needs attention item. The compact result states that the current rules found
no candidates, leaves Rules available, and offers Done. This is a scan result,
not a guarantee that the conversation contains no noise.

DELETE `/api/content-cleanup/scans/{id}` ends the review, without applying its
selections or changing canonical message versions. It refreshes/locks the owned
scan and its bound job, saves a `cleanup_dismissal` receipt, and removes the scan
and decisions in one transaction. The task becomes committed, including when
previously failed, so no orphan retry task remains. Active scan/apply jobs and
just-retried failed scans cannot be dismissed. Admission identity is preserved;
the existing job/index support this change without a new migration.

Repeated DELETE returns 204 only when the same account's dismissal receipt still
exists. Missing/foreign scans without that receipt remain 409. GET
`/scans/{id}/dismissal` returns DISMISSED with server time, REVIEW with a live scan,
or 404 if neither is available to that account. It never replays deletion. The
cleanup `/outcome` contract still returns 404 for dismissal rather than declaring
it a successful cleanup. Receipts contain no removed text and use existing job
storage; active-result expiry is a view limit, not a deletion deadline.

Empty-result Done and Task Center ignore share cancellable, 20-second requests.
Unknown results offer a read-only check; an existing review requires an explicit
retry. Failed reads remain beside their row/action. Confirmed removal updates
cached lists before background refresh; unmount/account-generation guards reject
late callbacks. Task Center captures the visible row before removal and restores
adjacent-row or result-notice focus, unless the user moved to another control.
Saved DELETE selections receive a conditional discard confirmation; closing the
dialog still preserves the review. Revisiting a dismissed review shows an ended
state and retains existing previous/newer navigation.

### Administrator publication recovery

System-rule list/state reads expose a `publication_token` over the canonical rule
and public name/revision/publication timestamps. It is a concurrency base, not an
authorization credential. New Web includes `base_publication_token` on publish
and withdraw. The server compares after taking the canonical Rule lock and
refreshing already loaded Publication objects; stale writes return 409. Personal
labels, enablement and newly learned private revisions do not change this base.
Legacy callers may omit it; this does not make their writes concurrency-safe.

GET `/api/admin/noise-rules/{id}` is a Root-only, read-only current-state check.
PUT publication keeps existing fields and adds the committed `rule` state.
DELETE accepts an optional JSON base and `return_state=true` for a 200 state
response; legacy bodyless DELETE keeps 204 behavior. Acknowledgements are built
before the write lock is released; audit and state commit together. No migration.

Web acknowledges before background list/history refresh. A lost response retains
the intended change and offers a bounded read-only check, never automatic replay.
Matching current state is reported as matching, not proof that this request made
the change. Differences show current and intended names/versions. Keeping a draft
adopts the explicitly reviewed base and still requires a new confirmation; using
current state discards only the draft. Reads and writes have a 20-second deadline.
Reopened history refreshes, and state checks also refresh the expanded history so
newly published match text is visible. Failed reads retain text but disable cached
choices. Match-role/mode/boundary labels are localized. Personal grants, admitted
scans, KEEP defaults and canonical source remain governed by the existing rules.

### Selection scope

GET `/scans/{id}/review` adds `selection_summary` with `selected`,
`selected_elsewhere` and `protected`. One SQL aggregate statement counts the
entire rule/conversation/selected-only filter and the remaining DELETE decisions
in the same owned scan; pagination never changes the totals. Protected counts
describe stored classifications, not a promise that all other candidates are
safe to delete. The existing source/version checks still govern mutations.

The review shows the current scope's selected/protected counts and, when relevant,
states how many selections lie in other groups beside the preview command.
“View all selections” clears rule/conversation filters, group search and pagination,
opens selected-only detail and transfers keyboard focus there without changing a
decision. Failed or in-progress reads suppress precise scope counts; an older
server without the additive summary retains the explicit all-scan preview scope
and navigation. Group rows disclose nonzero protected/conflict counts.

### Global scan admission recovery

The rule library's explicit global scan sends an optional UUID `Idempotency-Key`
to POST `/rules/scan-existing`. With a key, an account/key-scoped PostgreSQL
transaction advisory lock serializes admission. The existing BackgroundJob
idempotency column initially retains the request receipt; the private payload
also preserves `cleanup_request_key` when completion replaces that column's key.
A retry finds that exact task
before selecting current conversations, including after source revisions change.
No extra task or new scan snapshot is created for the same retained receipt.
When its review was deleted, POST returns 409 rather than recreating it.

GET `/rules/scan-existing/requests/{request_id}` returns `{found:false}` for a
missing or other-account request, or `{found:true, job_id, status, scan}` for the
owner. `scan` may be null after a review ends/closes. This endpoint neither admits
a job nor changes a review decision. It uses existing task-record retention,
not a new permanent request table. No credentials or conversation content enter
the receipt key. An invalid UUID is rejected by normal request validation.

A new explicit key requests a fresh current snapshot, including updated personal
exceptions even when message/rule revisions did not change. Distinct deliberate
requests are not silently merged. Old callers without the header retain the prior
source/rule/current-revision reuse behavior. Archived conversations remain excluded;
scans still pin applicable rule revisions and create only KEEP/protected candidates.

GlobalCleanupScan stores only the unconfirmed request UUID in account-namespaced
sessionStorage. Closing/reloading the page does not automatically resubmit it.
Reopening offers a bounded read-only check: a found task is acknowledged, a missing
task permits explicit retry using the same key. Storage failure falls back to
memory with an inline warning while the result is uncertain. The server performs
all ownership checks; browser storage is not authorization. Requests consume an
abort signal and 20-second deadline; late callbacks after authentication changes
cannot clear another account's record or update its cache.

Acknowledgement appears beside the start command and does not await pending/task
list refresh. It links to the existing task center; settings/review overlays close
first. A closed review has truthful terminal guidance instead of a broken review
link. Empty scope/no active rules create no task and explain the next action;
no-active-rule failure also refreshes displayed rule settings. No auto-rescan,
automatic cleanup or new worker is introduced. Migration 0049 below indexes the
independent admission lookup.

### Rescan recovery (local, 2026-10-07)

POST `/scans/{id}/rescan` accepts an optional UUID `Idempotency-Key`. Its receipt
key includes the original scan, request and account, and is serialized by a
PostgreSQL transaction advisory lock. Retries resolve the retained task before
accessing the original scan or reevaluating current source/rules. New keys create
fresh scans of the original active targets; import parent bindings survive.
Legacy no-header calls still create fresh scans.

GET `/scans/{id}/rescan-requests/{request_id}` checks the owner's receipt without
writing. A found task returns `{found:true, job_id, status, scan}`; `scan:null`
means the new review has ended/closed, including after real apply. A missing
request requires access to the original review and returns `{found:false}`;
foreign/inaccessible originals return 404. Retrying a retained ended request
returns 409. Receipts use existing task retention, not indefinite deduplication.

Migration `20261007_0049` adds an owner/type/JSON-expression index for the private
`cleanup_request_key`. New global and rescan jobs retain the key in payload;
completion preserves a legacy job's original key before replacing it. Previously
completed jobs whose original key was never retained cannot be reconstructed.
The completion lookup remains compatible. No scan, source or decision is rewritten
by this migration. The tested downgrade removes only this index.

`previous_scan_id` is additive scan metadata from the owned task. The panel owns
one rescan controller shared by the footer, conflict preview and FAILED/STALE
entry. Unconfirmed request UUIDs use account/original-review sessionStorage; no
automatic replay occurs. Bounded reads/writes, unmount abort and authentication
generation checks protect callbacks. Unknown results offer read-only checking,
then explicit same-key retry if missing. Ended reviews are acknowledged rather
than silently queued again. Task-list refresh never delays opening a confirmed
new review. Storage failure is disclosed beside recovery.

When saved selections exist, confirmation explains that they remain in the old
review and the new review starts with KEEP. No decisions are copied to new source
offsets. Navigation offers the previous review and a return to newer reviews,
even when the previous review is unavailable. Each revisit reads fresh scan,
group and page data; failed scan reads cannot leave actionable stale candidates.
Keyboard focus returns to the review heading. Footer feedback occupies its own
row so the preview command keeps a stable position on narrow screens.

### Import entry and review navigation

Import completion includes the latest existing noise scan for that import. It can
open the shared review without closing the completion summary; Escape restores
the same trigger, including after rescan. Loading failure offers a read-only retry
and does not invalidate the completed import or enqueue another scan. Running
scans show progress without blocking Reader navigation. An empty result means
no pending scan, not a claim that the content is noise-free.

GET `/scans/pending?import_id=<UUID>` checks ownership of the import and returns
at most its latest owner-scoped `content_noise_scan` job's pending scan. It uses
the existing job `parent_task_id` association, never a title/time guess. Rescans
of an import retain this association and source. Completed/dismissed latest scans
do not reveal older scans as current; those older records keep their existing
Task Center lifecycle. The unfiltered pending endpoint remains compatible.

GET `/scans/{id}/groups` accepts optional `q` (max 200 characters). Search trims
the title query, matches case-insensitively with literal wildcard characters,
and filters before counting/paging. It is scoped to the already authorized scan.
Search discovers groups only: it never changes the review filter or decisions.
Web debounces searches, cancels obsolete reads and retains manual error retry.

Candidate detail explicitly names the current conversation/rule, total candidates
in that scope and selected-only mode. A conversation group can expand to every
rule for that conversation, or return to all candidates in this scan. All these
filters reuse the same server-side, cross-page decision path. Preview always
includes all saved selections in the scan, including selections outside the
currently displayed group. Desktop groups stay beside the long candidate list;
small screens retain the existing group/detail return control.

Entering preview focuses its Back action. Returning retains candidate page,
decisions, expanded contexts, scroll position and the preview trigger. The hidden
selection view stays mounted while the preview is active; this does not keep
candidate queries polling or expose hidden controls to keyboard navigation.
Scope and loading changes do not acquire or delete source text.

### Candidate and result presentation

The full-message preview additionally returns optional `removed_ranges` entries
with `start_offset`/`end_offset` in Unicode code points. These are the already
selected, safety-checked occurrences, in source order; conflicted messages return
an empty list and identical before/after text. Server preview construction joins
the retained slices once rather than recopying the message per occurrence.
The preview token, apply gate, full text and pagination contract are unchanged.

`CleanupChangePreview` verifies ordered, nonoverlapping ranges and checks that
removing them exactly reproduces `after`. Only then does it highlight and strike
the marked text. Previous/next controls move the two local text panes to the
same deletion boundary, without scrolling Reader or changing selections. Full
text remains selectable/copyable; zero-text after-boundary markers do not enter
copied text. Mobile panes are shorter to keep the two views close. Missing,
malformed or inconsistent metadata falls back to complete plain text, with no
guessed markers; existing conflict warnings and confirmation guards still apply.

Candidate rows show the entire exact match with the shared mark colors, a short
surrounding excerpt, detection reason, localized role and source line. Excerpts
collapse whitespace and retain up to 64 Unicode code points on each side; they
never change the exact match or server offsets. Multi-conversation scans show
each row's conversation title without requiring expansion.

“Context and rules” expands the full returned context, selected after-context,
explicit exception/learning actions and any available Reader locator. It is a
44px keyboard-operable disclosure; same-row selection refresh preserves its open
state. Collapsing details does not change a decision or learn a rule. Complete
before/after message text remains in the mandatory preview before applying.

Confirmed results use a content-sized dialog, bounded to 88dvh, with a fixed
title and scrolling result body. They remove the former selection, scan command,
rules entry and review instructions. The result receives focus; failed source
reads retain their own retry without another apply. Preview omits old selection
save feedback and duplicate application-error text. This presentation does not
change detection, write/recovery behavior or the bounded task-result lifetime.

Decision PATCH responses acknowledge committed selection separately from follow-up
reads. The single-item/batch decision endpoint retains the existing `CleanupScanRead`
shape, computed inside the transaction and returned after commit. Filtered bulk
decisions preserve `matched`, `skipped_protected`, `scope`, and `decision`, adding a
`scan` snapshot with the same authoritative counts. Neither response adds source
text. Ownership and explicit-decision validation are unchanged.

Web cancels older review/scan reads before a decision, applies confirmed counts
immediately, then refreshes lists independently. Closing during a write does not
discard the same-account query update. Old candidates cannot be edited/learned
while refreshing or after a failed refresh; the latter labels the displayed list
as the previous read and offers retry. A fresh preview remains available using the
confirmed count. No client-side guess converts a requested deletion to a saved
decision: the server can instead mark a changed source as conflicted.

Selected-only lists clamp out-of-range pages after a successful read, then restore
focus to a real candidate. Small-screen group/detail navigation restores the source
group control. Review pages, groups, scan detail and preview reads consume cancellation
signals and a 20-second deadline; workspace list/preview retries are explicit.

A failed preview refresh keeps any old preview visibly identified as such and disables
confirmation. An apply error also pauses confirmation until **Refresh changes** succeeds.
Refreshed differences retain source-conflict warnings and the existing rescan flow;
they never relocate a stale selection. Completion recovery is defined below; a
missing scan alone never proves success.

## Completion recovery (local, 2026-10-07)

Completed applies keep a small owner-bound receipt in the original
`content_noise_scan` BackgroundJob, indexed by `cleanup-apply:<scan UUID>`.
The task must match the scan owner, type and payload binding; a missing task can
be replaced by a minimal receipt task. There is no new table, content copy or
cleanup-specific version history. The final conversation's changes, APPLIED
markers, receipt and scan deletion share the caller's final transaction. Earlier
conversations keep their existing independently committed resumable markers.

`GET /api/content-cleanup/scans/{id}/outcome` returns COMPLETED, REVIEW or APPLYING,
with applied/conflict/remaining counts and nullable completion time. Live state is
read under a scan lock; a completed receipt is checked again when the scan has
disappeared. Unknown, dismissed and foreign scans return 404, never assumed success.
Completed counts are cumulative across interrupted attempts. Repeated POST apply
returns the last successful POST's original applied/conflicts response without
creating versions; this per-attempt count can differ from the cumulative outcome.
Old GET scan remains 404 after successful application.

Task Center exposes the completion only within its ordinary terminal-result
window, starting at cleanup completion. Owner outcome/replay can use the underlying
task after that view window; there is no permanent history UI or new notification.
Public task responses omit the receipt's internal POST replay field. Account
deletion cascades its task/receipt normally.

The Web distinguishes an unconfirmed apply from a confirmed apply whose source
reload failed. **Check cleanup result** reads only; its failures allow retry.
**Reload source** also reads only, with cancellation and a 20-second limit. A
completed task can reopen the saved result after page reload. Authentication
generation checks prevent late mutation callbacks from updating another account.

Preview counts name selected fragments rather than promise removals. When the
returned preview contains all selected messages and all conflict, confirmation
is disabled and rescan is available directly. Larger paged previews do not imply
that unseen messages have been checked by the browser; the server always rechecks.
On mobile, opening source editing closes the originating message-action sheet so
its outside-click handler cannot steal the editor's first text selection.

## Scan Scope

Source selection scans include `message_id`, `selection_start_offset` and `selection_end_offset`. All three fields are required together, the range must be non-empty and inside the current persisted MessageVersion, and active detectors are evaluated inside that range before the manual fallback is considered. A fully selected structural occurrence keeps its detector identity and evidence. A partial structural selection expands to the exact candidate boundary and is kept by default for explicit review. A selection with no rule match remains a manual candidate. Selection text is never copied into scan persistence. Unsaved editor changes must be saved before scanning so the offsets have stable server authority.

General review scans support the current conversation, a selected set of active conversations, or a one-time snapshot of all active conversations. The Rule Library can explicitly queue a low-priority scan of all active conversations, including project and unclassified conversations. Archived and deleted conversations are rejected when targets are created and again when the worker reads targets or applies a decision.

Import commit is independent from review. A successful import queues a `content_noise_scan` job that yields between bounded message batches. In the elected supervisor, each new batch gives imports and regular background work priority for the first minute of its own queue time. It can run immediately on an idle slot. After one minute it joins normal account rotation. A scan that has processed its expected nonzero message count also enters normal rotation for a final cursor check. Counts never authorize publication. The worker still verifies the remaining source rows and cancellation state.

## Position Authority

An occurrence stores a rule revision, conversation/message/version identity, Unicode code-point offsets, display line/column, reason and review decision. It does not store message bodies, Markdown copies, context, file names or attachment content. Context is generated from the referenced `MessageVersion.display_text` only when a review is opened. Scans and targets retain the account ownership needed for access checks.

Variable-length fenced and inline code, indented code blocks, dollar and LaTeX-delimited math, Markdown link destinations, reference definitions/uses, autolinks and attachment references are protected. Both decision writes and apply recheck protected regions; source editing is the explicit way to change them. A changed current MessageVersion, an archived target, overlapping ranges, or a deletion that would empty the message creates a conflict instead of changing content. Application reruns the detector and role guard against the immutable MessageVersion range; a stale or no-longer-matching candidate cannot be deleted.

## Apply

Only explicit `DELETE` decisions are applied. The service revalidates target and version authority, creates a normal MessageVersion, rebuilds render blocks, attachment occurrences, annotation anchors, search and TOC, and advances the offline revision. Existing MessageVersion history remains the sole recovery mechanism; there is no cleanup-specific or batch undo.

Each conversation commits its versions and `APPLIED` occurrence markers together. A retry skips those completed markers. A scan row lock and renewable five-minute apply lease prevent simultaneous requests; failures return the remaining work to review, and an expired lease can be recovered without replaying completed changes. Successful apply deletes the completed scan, occurrences and its rule snapshot. A zero-match scan retains a readable completion until dismissed, preventing the client from polling a deleted result. Explicit ignore deletes the scan. Closing a dialog keeps saved selections, including source-selection scans. A rescan creates a new scan over the original active conversations and never guesses positions after source changes.
# Personal built-in rule switches (working tree, 2026-09-30)

`content_cleanup_rule_preferences` stores per-user enablement separately from
the global built-in registry. The existing rule PATCH accepts only `status`
for a built-in and writes the requesting account's preference; name/matcher
changes are rejected. List responses show effective personal status and new
scans exclude that user's disabled rules. A different user or Root Admin sees
their own preference, and existing scan revision snapshots remain pinned.
Migration `20260930_0036` adds explicit decision timestamps and apply leases.
Legacy `DELETE` candidates reset to `KEEP` because old records cannot prove
whether selection was automatic or deliberate; content and candidate locations
remain intact. The new detector version is `noise-v4`.

## Personal exceptions and learning (working tree, 2026-10-01)

### Exception recovery (local, 2026-10-07)

GET the occurrence exception preview additionally returns `exception_saved`,
`decision` and `scan: CleanupScanRead`. Exact-scope existence is owner-scoped;
the current decision is independently reported. The read does not save an
exception or change a decision. POST retains `id` and adds a scan summary
serialized before the save transaction commits. A later DELETE choice must not
be mistaken for a successfully kept candidate merely because its exception exists.
Source changes still reject preview/save; no guessed source positions.

The editor's reads and writes have cancellation and a 20-second deadline.
Failed/refreshing scope and failed saves cannot confirm cached preview tokens.
Unknown save responses offer a read-only result check. Only a fresh matching
exception plus KEEP resolves as current desired state, not proof of a particular
request; otherwise the user reviews a fresh scope and explicitly confirms again.
Failed checks retain recovery. Confirmed results update the scan and cached
candidate decision before returning, independently of list refresh. A selected-only
page removes only the confirmed occurrence. Old absent fields remain readable
but never establish saved-state evidence.

The review subtree remains mounted while exception/rule editors are shown;
expanded contexts, filters and paging survive. Return restores scroll/focus unless
the user has already interacted with the review. The list separates known
revocation from background-read failure, removes confirmed rows, clamps shrinking
pages and provides explicit refresh. Unconfirmed revocation offers an idempotent
retry; a list refresh alone does not claim a write succeeded. A repeat after a
fresh list already omitted the row does not decrement the remaining total again.
Revocation return focuses the next available row or section heading without
waiting for an unrelated slow read. Authentication-generation checks prevent
late cache/parent writes after account changes.

Scope highlights use the shared mark tokens and localized roles. Exact text is
fully available in a keyboard-scrollable bounded region; detailed scope and
revocation instructions are expandable. No semantic scope, automatic learning,
default KEEP, source text, schema or package-format changes.

### Rule editor recovery (local, 2026-10-07)

Rule trial, save, list and revision reads consume optional cancellation signals
and a 20-second deadline. The editor cancels its request on unmount and guards
cache/parent callbacks against an authentication-generation change. Confirmed
saves cancel older list/revision reads, patch an existing owner list with the
returned rule and close the editor. Background invalidation does not delay that
acknowledgement. An absent list cache is not seeded with a falsely complete
single-rule result. Returning to the library focuses the edited rule or the
new-rule action and announces the confirmed save.

An unconfirmed save keeps the submitted draft and disables another trial/save
until **Check save result** reads the existing owner rule list. Exact agreement
across name, text, role, case, mode and boundary confirms that the intended
configuration is current; this is state convergence, not attribution to a
particular request. New-rule checks additionally require that exact revision's
personal grant. The Web follows the server's trimmed name/text normalization.
Otherwise the current selected rule is compared with the draft; no read writes a
rule or source. Read failures retain the pending check and permit another read.
A missing/inaccessible rule keeps the draft with an unavailable message.

Comparison uses fresh explicit reads, removes the previous comparison when a
read starts, and never offers a stale base after read failure. Localized field
rows show the server and draft values, including name and case handling. Selecting
the base leaves the draft intact, discards the old trial and focuses **Preview and
test**. Only a new trial plus explicit confirmation can write it. Expired trials
have a localized rerun path. These changes do not alter rule identity, grants,
revision creation, review decisions or automatic-deletion policy.

### Exceptions and explicit learning

Migration `20260930_0037` adds account-owned exceptions. An explicit preview and
confirmation bind the selected rule revision, canonical role, literal text and
up to 48 Unicode code points on each side, including message-edge flags. The
scope must match exactly; a rule revision or context change is reviewed again.
Exceptions run after detector precedence, so an overlapping generic detector
cannot recreate the same ignored hit. They apply to future scans and set only
the confirmed current candidate to KEEP; other existing decisions stay intact.
Ordinary KEEP never learns a persistent exception. Settings list and revoke
exceptions with pagination. Tokens bind the account, source version and scope,
expire after ten minutes, and cannot be used by another account. Confirming the
same scope concurrently creates one exception. Manual selections have no
automatic rule to exempt. Scopes over 4,096 characters require a smaller match.

The review and rule settings use the same learning/editor flow: explicit text,
role, case handling and boundary, then a deterministic trial, then confirmation.
The default matcher is EXACT. Trials check at most 100 active messages and
250,000 characters; messages over 20,000 characters are skipped. The UI reports
scanned, skipped, matched and protected counts and up to ten contextual examples.
A current-conversation trial is available when learning from a review. This is
a bounded trial, not a claim that every conversation was checked; a normal
low-priority full scan remains available from the rule library. Trials do not
persist source examples or alter rules/content. Confirmation tokens bind the
account, normalized configuration and edit base and expire after ten minutes.

Edits append/reuse immutable matcher revisions and check the supplied base revision
under a rule-row lock. Rule reads additionally return an opaque account-scoped
`edit_token`, covering the effective revision, personal name/switch/hidden state
and persisted preference update time. Web trial/learn supplies `base_edit_token`;
name-only changes therefore invalidate an old editor even when matcher revision
is unchanged. Lock acquisition refreshes already loaded Rule/Preference/Publication
objects before comparison. Explicit learning and hiding use the same rule lock.
Responses capture the saved rule/token before releasing the commit lock.

Trial signatures bind this personal base too. Legacy trial callers may omit it:
the server binds the observed base and returns it. Confirmation without the field
recomputes the current base and verifies the signature, so omitting it cannot
bypass a change after trial. Old in-flight edit trials issued before this update
must be rerun. Direct legacy PATCH may still omit concurrency metadata; clients
that need stale-form protection must send the returned base token. No migration
or duplicate matcher revision is needed for name-only edits. Editing preserves
the existing switch unless `status` is explicitly supplied; explicit new/repeated
learning continues to enable/recover the user's rule.

Explicit null clears a role filter. Conflicts preserve the Web
draft, show the current server configuration and allow adopting that base before
another trial. Settings expose paginated revision history. The legacy explicit
create/PATCH endpoints remain compatible; the new Web uses trial/learn for
configuration changes. Personal enablement remains independent of built-ins.

Bulk selection reclassifies legacy protected KEEP rows instead of failing the
whole batch. Balanced/escaped parentheses in Markdown destinations are protected.
## Acquired revisions and system publication (working tree, 2026-10-01)

### Personal rule actions (local, 2026-10-07)

Personal enable/disable, selecting an entitled immutable revision and hiding a
rule retain the existing PATCH/DELETE contracts. Web requests consume cancellation
signals and a 20-second deadline. A confirmed response cancels older list/history
reads and immediately patches the actual returned rule or removes the confirmed
row; background invalidation does not delay acknowledgement. Removal restores the
next visible row (or previous row/new-rule action) and announces the result.

An unconfirmed action blocks further writes for that row and offers a fresh
read-only list check. Matching status/revision or an absent removed row establishes
current desired state, not proof of the original request's causality. A mismatch
shows the latest settings and requires another explicit choice; it never toggles
back or repeats deletion automatically. Failed checks keep recovery available.
Unmount aborts requests, and authentication-generation guards prevent late cache
or parent updates after switching accounts. Reopening/reloading reads current
rules and never replays an action. This is not a durable offline operation queue.

History reopens with a fresh read. Failed/refreshing history can show prior values
but cannot select them. List-read failures retain confirmed rows and disable
changes until a successful retry; local acknowledgement remains distinct from the
refresh error. History uses localized role/match/boundary labels, exposes case
handling, and bounds long text in a keyboard-scrollable region. Scans already
admitted retain their pinned source/rule revisions, decisions and content.

Migration `20261001_0038` establishes existing literal revisions as personal
grants before changing source-account deletion to SET NULL. It adds explicit
system publication, old-ID aliases and personal label/current-version/hidden
preferences. Historical rules are not automatically published. Equivalence
includes matcher version, literal, role, case, boundary, normalization, distance
and scope; only identical complete historical revision sets receive aliases.
Old revision parents, exceptions and pinned scan references remain intact.

Equivalent explicit learning reuses a canonical identity and immutable revision
under a PostgreSQL configuration lock. Editing locks that identity, checks the
base version (including optional UUID), reuses an equivalent version within the
identity or appends one, and grants/selects it for this user only. Independent
historical lineages are not silently merged after a converging edit. Personal
history exposes only entitled versions, with the current effective version first.

Root Admin publishes a specified validated configuration and public name. The
candidate list contains matcher configuration, validation state and source-account
existence, never a private label, sample context, filename or source conversation.
Publication and withdrawal are audited. A scan retains its admitted immutable
revision after withdrawal; a successfully applied literal match grants that version
in the same transaction as MessageVersion and the durable APPLIED marker. Merely
listing, selecting, scanning or keeping a public match does not acquire it.

One personal row combines held/public availability. An acquired/learned selected
version remains selected when a newer public version appears; the user may select
another entitled version explicitly. Withdrawal falls back to a held version if
the selected public version was never acquired. Removing a personal rule only
hides/disables it and keeps history, grants and ongoing reviews; learning again
restores it. Personal names and switches do not alter anyone else's configuration.
Deleting the author retains shared rules, versions and grants and clears source
links. Full-family format health behavior is in `ADAPTIVE_IMPORT_CONTRACT.md`.
