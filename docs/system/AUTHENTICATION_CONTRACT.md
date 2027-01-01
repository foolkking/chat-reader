# Authentication and account contract

<a id="session-projection"></a>
## Request identity in the development build

Web sessions and extension devices reuse only the structure of two
parameterized queries. Every request binds its own digest, reads a new
database snapshot and refreshes any matching objects already in the session.
Neither query returns password hashes, session token digests or extension
grant secrets. The web query includes the account fields used by the session
response. The device query does not fetch the account email or display name.

Only the web middleware's single-use lookup keeps its checked values across
the conditional activity update. It closes the session before dispatch.
If another transaction wins that update, the lookup still rechecks the
session. Passive reads never renew it. Other sessions retain their existing
expiration behavior and write paths retain their own authority checks.
See the [PostgreSQL checks and timing](../execution/DEEP_OPTIMIZATION_2026-12-30.md#session-projection).

<a id="device-polls"></a>
## Extension requests in the development build

Each bearer request reads the device, its owner and the principal's credential
version in one database statement. All three credential versions must match.
Device inventory uses the same version rule. The server checks the registered
client, account eligibility, origin, grant expiry and access token expiry on
each request. A prior success never authorizes a later poll. Web session
logout and explicit device revocation are verified separately in the
[mixed workload](../execution/DEEP_OPTIMIZATION_2026-12-30.md#simultaneous-requests).

<a id="session-pressure"></a>
## Development build on 2026-12-31

When a measured budget of 1 GiB or less could fit the full verification but
currently falls short, one caller may ask the Linux allocator to release
unused pages. Calls share a five-second cooldown per process. The caller
checks the original deadline and measures the available bytes again. No
expected saving is credited. Unknown or insufficient headroom still returns
503. `reclaim_ms` records the time separately from verification. Other
platforms may return no pages. The stored Argon2 parameters still apply.

Activity updates and automatic revocation check the observed activity time,
credential version and unrevoked state in the write itself. If another
request changed any of them, the original request can read a fresh joined
snapshot once. A second conflict fails closed. A stale request cannot move
activity backwards, expire a renewed session or change a logout into expiry.
Read-only requests retain the statement snapshot semantics described below.

## Waiting before password submission

On a PostgreSQL server with measured capacity at most 1 GiB, the completed
setup response advertises `login_admission`. A supporting login page first
calls `POST /api/auth/login/admission` with an empty body, same origin and
cookies omitted. A waiting response supplies an opaque place and a delay of
400 ms to 20 seconds. The browser keeps the place in memory and sends it only
in `X-Login-Place` on the next check. The API retains up to 2,048 anonymous
places per event loop, in arrival order, until six seconds after the next
check is due. A rolling window of 12 includes active and queued password
requests and the last 1.25 seconds of ready responses. These checks use no
account lookup, database session, database connection, password slot or login attempt.

<a id="leave-admission"></a>

On cancellation, page exit, a changed account or an interrupted poll, a
browser that still holds a place sends one best-effort `DELETE` to the same
path. It specifies the place in `X-Login-Place`, omits credentials and the
body, and never waits for this request to finish before releasing the UI.
The same-origin check still applies. A well-formed cancellation returns 204
for a pending, unknown or already removed place. Only a pending place can
be removed. The operation cannot issue a ready response, adjust the
handoff rate, release an actual password slot or undo a successful login.
If delivery fails, expiry still applies. A client that did not receive
a place cannot cancel it early.

When the wait is cancelled the form clears the password. Once the enabled
field has been mounted, the same login attempt can return focus to it even
if no animation frame arrives. A newer attempt or a pending local cleanup
takes precedence. Cancelling a wait never submits a password.

Each poll runs through the usual origin checks, router, error handling and
request logging on one ASGI task. Only this empty POST with a single JSON
response avoids the streaming middleware bridges. While places are pending,
polls share a capacity reading for up to 100 ms. Password submissions still
check the current memory budget and perform the full credential verification.
During sustained demand the next check for a client with more than eight
places ahead uses the last 24 queue departure intervals. If these span at
least four seconds and the last departure is less than two seconds old, use
90% of the mean interval, capped at 280 ms per position. Otherwise use
120 ms per position. The 400 ms to 20 second bounds still apply. An empty
queue discards the measurements. The estimate affects only the next poll.
The authentication router omits the parser dependency in both eager and
deferred registration. Password submissions still use the global request
slot and the login endpoint's own database transaction.
The next delay includes the same outstanding requests as the admission
decision. Expiry scans run when the earliest possible deadline arrives.
Renewals never move a browser behind later arrivals.

Submitting before setup completes also requests an anonymous place. A server
without a capacity constraint answers immediately. The user can cancel once
the first check takes 500 ms or the server returns a waiting response.
The browser stops on an account change,
page exit, failed check or six-minute deadline. An expired place, restart or
switch to a different API process can end the wait. The user must initiate a
new attempt. A ready response only advises when to submit. The browser checks
local cleanup and the session generation again before sending the password
once. Existing direct clients and completed setup responses without the flag
retain the ordinary login path. All submissions still use
the verification, throttling and transaction rules below.

## Password workspace under memory pressure

For an eligible attempt, login verifies the complete stored Argon2 hash. An
unknown email gets a full dummy verification. With a detected capacity of at
most 1 GiB, PostgreSQL login requests wait asynchronously for one slot for up
to eight seconds. The ordinary local password lock can wait at most 1.5 seconds
within that deadline. Already authenticated reads use their own slots.
The check reserves room for the larger of the configured and encoded workspace
plus a 4 MiB margin. Admission is a point-in-time measurement. Other processes
can still consume memory, so this does not guarantee that a given host fits.

In the optional 256 MiB shared process, login, registration, password reset
and password change use the same asynchronous slot. The lock may use the
remaining time before the original deadline. Between jobs the supervisor
yields for up to two seconds to pending credential requests before taking
its place in the workspace queue. This handoff holds no database lease.
Login preflight also takes the workspace lock before opening a database
connection. With socket activation enabled, a
password request asks Web to drain existing responses. Verification checks
the live memory again against the stored cost under the same lock. Neither
drain nor queue contention authorizes access.

On contention, insufficient headroom or an Argon2 allocation failure, login
returns HTTP 503 with `Retry-After: 3` and `Cache-Control: no-store`. It does
not issue a session, increment either login counter or replay the password.
Existing sessions use their usual expiration, revocation and version checks.
HTTP 401 and 429 retain their credential and throttling meanings.

Login ends its read transaction before verification. The write transaction
serializes the source and address counter, locks the user then the principal,
and rechecks ownership, eligibility, address, credential versions, hash and
account backoff. Session issuance, login timestamp and successful attempt
accounting commit together before the response sets a cookie. Operational
measurements distinguish queue, lock, memory and allocation failures without
logging addresses, hashes, request bodies or cookies. See the
[small-server diagnostic](../testing.md#compact-diagnostic-20261227).

## Parallel browser pages — deployed in v0.1.33, 2026-12-06

An already authenticated online page must not wait for another tab's IndexedDB
outbox transaction. `bindAuthenticatedOfflineContext` still validates the server
identity, isolates the account and handles pending signout cleanup before granting
access. Resuming AUTH-blocked outbox/preferences work then runs independently,
with the captured account generation, abort signal and current server session
checked inside transactions. It preserves operation IDs and notifies the existing
outbox synchronizer after recovery; storage unavailability is not a failed login.
There is no new page-count cap or change to device-grant policy. Explicit logout,
local locking and genuine database-deletion conflicts retain their protections.
See [local tests and tablet limitation](../evidence/tablet-input-2026-12-06/README.md) and
[exact CI and production receipt](../evidence/tablet-input-2026-12-06/production.json).

## Current rule — implemented 2026-11-05, deployed 2026-11-06

The approved product rule now separates server sessions from explicit trusted
device access. Natural expiry/missing cookies and service outages no longer lock
trusted local copies or replace an already opened page. Explicit security
revocation/local lock still fence data; legacy unupgraded authorization keeps its
old protection. See [current consolidated contract](COMPREHENSIVE_OPTIMIZATION_CONTRACT.md).
This supersedes blanket expiry/401-lock descriptions in the dated sections below.
Production schema is `20261105_0059`; exact CI and deployment are recorded in
the [release receipt](../execution/RECOVERY_CONSISTENCY_RELEASE_2026-11-06.md).

Runtime status synchronized: 2026-11-06. The multi-account contract is deployed
in current source `67e6336`, schema `20261105_0059`. Earlier dated working-tree
or local verification labels below retain their checkpoint meaning, not a new
unshipped account migration. Current release and authenticated-browser limits
are owned by [Project State](../../PROJECT_STATE.md).

## Coherent credential checks — 2026-10-30 released in 127eae5

Session, principal and user credential versions are loaded in one joined SQL
statement, refreshing cached ORM identities. Under PostgreSQL READ COMMITTED,
separate reads can otherwise straddle an email/password credential commit and
falsely reject or revoke the deliberately retained session. An in-flight read
may observe the coherent pre-commit snapshot; the next read must observe the
new versions/revocations. All existing token, expiry, status, role and version
checks remain; this does not retry mutations or relax authentication.
Full CI `41041436271` passed deterministic PostgreSQL interleavings and the
existing real SMTP/browser recovery gate; production acceptance is recorded
in the release log, not inferred from the earlier failed runs.

## Page-method boundary — 2026-10-30 source

This app has no Server Actions or page form POST handlers. The existing Next
proxy rejects non-GET/HEAD methods on matched non-API paths with an empty 405,
`Allow: GET, HEAD` and `Cache-Control: no-store`, before authentication redirects
or action decoding. It issues no cookie and does not depend on `Next-Action`
header contents. All `/api/*` methods retain their existing routing, session,
origin and authorization checks. GET/HEAD page, Share and offline behavior is
unchanged; this is not a new authentication grant or a log-error allowlist.
Actual-proxy policy tests cover production and both test auth modes, while a
mounted HTTP regression joins the existing full PWA gate.

## Explicit image-copy capabilities — 2026-10-22 source

Only exact GET/HEAD `/api/public-images/{43-character-url-safe-token}` adds a
public-by-link exception. Creating capabilities, full-message source plans and
SVG-preview uploads remain owner-scoped behind existing authentication and
write-origin protections. It neither unlocks private attachment routes nor
changes Share/session semantics. Capabilities deliberately outlive login and
Share credentials; file removal/blocking revokes availability. See the
[copy contract](MESSAGE_MARKDOWN_COPY_CONTRACT.md).

## Registration policy recovery (local, 2026-10-07)

Root `GET /api/admin/access` and registration PUT add an opaque policy `revision`.
`PUT /api/admin/access/registration` accepts optional `base_revision` and optional
`mode`, so new callers submit only changed fields; legacy mode-only calls still
preserve verification, approval and password-reset flags. Policy revisions cover
the four editable fields, not SMTP discovery or timestamps. PostgreSQL serializes
writers, including first creation, and refreshes ORM state under a row lock before
the optional base comparison. A stale base returns 409 `REGISTRATION_POLICY_CHANGED`
without updates or a success audit. Old callers without a base have no optimistic
conflict guarantee. First flag-only updates retain the deployment registration mode.

The response snapshot is captured inside the transaction and delivered after commit.
`REGISTRATION_MODE_CHANGED` remains the audit action; metadata contains only changed
policy fields, preserving the legacy `mode` name. No-op writes and checks do not add
success events. Audit failure rolls back policy changes. Explicit attempts to enable
email verification still require configured SMTP. Unchanged verification need not be
resent and does not block unrelated edits when mail becomes unavailable. Approval,
verification, ordinary session issuance and existing-account eligibility rules remain.

The registration form keeps drafts after conflicts or unconfirmed responses. Latest
reads update untouched fields, compare server values with the deliberate patch, and
require Save again or explicit Use server policy. Result checks only read; matching
values are reported without claiming which request saved them. Failed checks retain
recovery; another edit conflicts again. Reads/writes have 20-second bounds, cancellation
and mounted/authentication-generation guards. Messages and actions stay above the
invitation section; invitation drafts survive policy recovery and remote language
changes. See the [dated audit](../execution/ux-audit-registration-recovery-2026-10-07.md).

## Account form and device recovery (local, 2026-10-07)

Account identity and device sessions load independently. Failure in either read
keeps the other section usable, with a local retry instead of a false empty state.
Device Refresh preserves username/password drafts and focus. A username save
updates its saved baseline but retains input entered after submission, explicitly
marking it unsaved. An older identity read is cancelled before writing; refresh
does not start during that write. Reads combine caller cancellation with the
existing ten-second deadline and ignore results after unmount/account change.
Inaccessible 401/403/404 snapshots are discarded rather than shown as current.

An acknowledged logout-others POST immediately removes revoked rows and reports
completion. A failed following GET is a separate refresh error, never another
logout failure; cancelled older GETs cannot restore those rows. An unconfirmed
POST response keeps the outcome unknown and requires a successful device read
before another revoke. Neither path automatically repeats the mutation. These
are client state rules; authentication, revocation, email/password and local
signout-cleanup protocols remain unchanged. Scoped evidence is in the
[account recovery audit](../execution/ux-audit-account-security-recovery-2026-10-07.md).

## Access and session boundaries

Invitation lookup/consumption and administrator revocation now serialize on the
invitation row. Both INVITE_ONLY and OPEN registration consume an explicitly
supplied invitation once; invalid, expired, used or revoked supplied tokens are
rejected before account creation. Open registration without a token is unchanged.
Authenticated writes to legacy subject-key personal tables recheck the account
under a shared row lock, so stale requests cannot recreate private records after
disable/deletion. Details and cleanup recovery are in
[Administration Contract](ADMINISTRATION_CONTRACT.md).

Public login/registration/verification pages follow the device color scheme,
without reading an unbound legacy account preference cache. Authenticated
appearance continues to use account-scoped preference revisions.
An already retained locked account remains in the sign-in-required state when
the session transport fails even if the browser reports it is online. A network
transition during session verification retries the offline eligibility check;
it does not grant new authorization or discard data.

## Regular-account email change (working tree, 2026-10-01)

Account & security offers a new address plus the current password for USER
accounts. The server checks the password, normalizes and checks the address,
then issues an EMAIL_CHANGE grant in the existing verification table. SMTP
configuration is required; no new environment variable or migration is needed.
ADMIN email remains deployment-managed. The old address stays active until an
explicit confirmation; sending, viewing and resending do not change it.

The 30-minute, single-use grant stores only a digest and binds the user UUID,
target address, purpose and credential version. The URL uses
`/verify-email#purpose=email-change&token=...`, keeping the grant out of page
requests/referrers. Preview and confirmation require a valid session for the
same regular account. A signed-out recipient can sign in to the original
account in another tab and recheck the page. Opening/reloading the page never
consumes a grant. Resend verifies the password again and revokes prior grants;
cancel revokes the pending request. GET exposes only that account's current
unexpired pending address and mail-configuration availability.

Confirmation locks user, principal and current session in that order, rechecks
eligibility and grant validity, and updates email/verification time while
preserving UUID, ownership and the current opaque session token. User/principal
credential versions and the current session advance together. Other sessions
and outstanding password-reset/email grants are revoked in the same transaction.
The unique address constraint resolves competing confirmations with rollback;
failed attempts preserve both the original address and unconsumed grant.
Password change and password-reset consumption now follow the same user-first
lock order; reset consumption rechecks the grant after acquiring its lock.

Account/IP throttles reuse the existing auth limiter (5 per subject/IP and 20
per IP per hour for issuance). Preview and confirmation are also bounded. All
mutations retain same-origin checks and no-store responses. Delivery failures
leave the original address usable and permit retry; neither mail content nor
addresses/tokens enter diagnostic events. A lost confirmation response can be
reported as recovered success only after a fresh session read proves the
previously previewed UUID and target email. No local signout cleanup runs:
account-local offline copies, drafts and pending operations retain their owner.

Verification: `test_email_change.py`, `test_email_change_postgres.py`, and
`settings-email-change.spec.ts`. The browser suite uses real SMTP/PG flows,
includes offline reload and separately identifies the injected request/lost
response recovery case. Existing registration verification remains covered by
`settings-registration.spec.ts`. Complete run evidence is in the dated settings
execution record. The code is deployed as `ad223cd` on 2026-10-02; production
SMTP is unconfigured, so email delivery remains unavailable there.

## Explicit signout cleanup (2026-10-01 working tree)

Logout/password-change session revocation and local physical deletion are
separate outcomes. After successful revocation, failed/blocked database or
cache deletion locks the private boundary and exposes retry, preserving an
account-scoped cleanup record. The login page resumes durable cleanup. A same
account bind must complete pending deletion before reopening its store;
completion markers prevent stale tabs from deleting a later session's data.
When browser storage cannot inspect pending edits, logout requires an explicit
discard choice. Memory-only recovery remains on the current page if all browser
persistence fails. Details and recovery limitations are in the PWA resilience
contract. This does not change the expiry behavior: expiry/rejection retains
data for reauthentication and does not create a destructive cleanup request.

## Offline lock retention (working tree, 2026-10-01)

Expiration and private API 401 handling now lock and retain account-local data;
they no longer invoke the destructive logout cleanup. A runtime generation
fences ongoing IndexedDB, attachment, search, export and sync work. A persisted
per-account lock prevents a stale lease from unlocking a rejected/expired
identity. Only a newly accepted server session for that UUID clears its lock;
multi-account responses without a valid UUID fail closed. Private query caches
are cleared on lock/account change. Late 401 responses from a previous runtime
generation cannot invalidate a newly verified account, and locking an old tab
does not erase another account's newly established shared lease.

Explicit logout and password changes now inspect account-local pending edits,
conflicts and notebook drafts first. Users can sync, export a readable recovery
ZIP, or explicitly discard. The final action verifies the reviewed snapshot
under the sync Web Lock and an account-specific write freeze; a changed snapshot
returns to review. Other tabs temporarily stop accepting UI edits while their
components remain mounted. Network failure releases the freeze and retains data;
logout can retry an already-invalidated session. Successful explicit signout
clears account-protected data and lets its caller settle dirty form state before
navigating. It does not trigger a competing local expiry redirect during cleanup.
Cross-tab lease removal still immediately locks the other tab's private runtime.
Storage formats remain unchanged. See
`PWA_OFFLINE_RESILIENCE_CONTRACT.md` for transaction/sync behavior and pending
stage-four work. Production remains on its prior release.

## Registration verification (working tree, migration 20260930_0034)

Each account records `approval_status` (APPROVED/PENDING/REJECTED) and the
registration-time `email_verification_required` snapshot. Login and existing
session authentication require ACTIVE status, APPROVED approval and a verified
email if required. Administrative enable does not bypass either requirement.
Disabling or rejecting an account prevents a verification grant from activating
it. Requirements only apply to new registrations; migration preserves existing
active accounts. Legacy PENDING accounts become approval-pending. Legacy
disabled accounts with a recorded approval review are conservatively retained
as rejected because the former schema cannot distinguish rejection from a
later disable after approval; they do not silently regain login access.

`PUT /api/admin/access/registration` changes only provided, non-null fields.
SMTP host and sender must be configured before enabling email verification.
The response and access overview report `smtp_configured` as configuration
presence, not an SMTP health assertion. Administrator password-reset grants
remain available without SMTP.

Registration creates no session while either requirement is outstanding.
Verification sends a 30-minute grant, stores only an HMAC token digest, and
binds purpose, target address, account and credential version. The mail URL is
`/verify-email#token=...`; fragments avoid page request/referrer logging. GET of
the confirmation endpoint is not supported. The public page never consumes on
load. `POST /api/auth/email-verification/confirm` consumes the grant; it does not
create a business session. `POST /api/auth/email-verification/request` requires
the registration email and password, revokes older outstanding grants and sends
a replacement. Delivery failure keeps the account pending and offers retry.
Invalid credentials and unavailable/expired grants do not reveal account data.
Both public mutations enforce same-origin and bounded subject/IP rate limits.
Resend, confirmation, approval and disable serialize on the user row; concurrent
confirmation can succeed once and approval cannot overwrite verified eligibility.

`GET /api/auth/capabilities` is authenticated and reports account role, feature
policy, effective import limit (minimum of deployment and policy), merge limit,
and mail-configuration presence. It does not grant administrator API access.

Regression suites: `test_registration_verification.py` and the explicitly
enabled disposable-PostgreSQL `test_registration_verification_postgres.py`.
Browser SMTP/registration verification is in `settings-registration.spec.ts`;
its test mailbox is a fixture-only endpoint, absent from the application.

## Session recovery and browser persistence (deployed 2026-09-30)

The private Web boundary distinguishes session verification, an unavailable
authority, unavailable browser storage, and an expired offline lease. Auth
HTTP requests (including response bodies) have a 10-second deadline; private
initialization has a 15-second overall deadline and explicit retry/sign-in
actions. API failures never grant a new session. `reauth=1` keeps the recovery
sign-in form open even when the server still recognizes its cookie.

Successful login/registration navigates before local initialization. Online
use selects the verified user's Dexie namespace without requiring a database
open; unavailable browser persistence cannot turn an accepted password into
invalid credentials. Only the owner principal may claim a pre-account legacy
database. Existing legacy bindings and v1 package readability are preserved;
logout retains the binding so a failed deletion cannot expose it to another
account. The service worker starts only after private initialization (and is
excluded from public authentication and Share pages).

Overlapping verification is suppressed and abandoned checks cannot redirect
after navigation. Cross-tab identity changes hide the old account immediately.
An expiry timer rechecks trust at the last server-confirmed deadline, including
offline use. Logout removes the offline lease and presence marker immediately;
storage cleanup is attempted independently and navigation waits at most three
seconds for it. OS-downloaded files remain outside this boundary.

The API runs synchronous authentication database work in a worker thread so it
does not block the ASGI event loop. Sliding cookie renewal preserves explicit
route-level cookie deletion after a password change. Session lists exclude
expired and outdated credential versions; malformed login emails return the
same generic credential failure; password-reset availability honors the admin
policy as well as SMTP configuration. Orphaned regular-user principals cannot
fall back to legacy owner authority. No migration or session-cookie format
changes are required.

Regression ownership: `apps/api/tests/test_auth.py`,
`apps/web/e2e/auth-recovery.spec.ts`, `auth-gate.spec.ts`, and
`multi-account-auth-contract.spec.ts`. The CI auth gate provisions both a
synthetic email and password; missing email previously skipped its real browser
tests. Source `5877558070311d1728974198f37a4500d25233b1` is deployed to King.
The operator confirmed successful login and library entry after a forced
refresh; CI's 16 authentication browser tests and production health/anonymous
boundary checks passed. This confirms the reported stuck-login recovery;
it does not claim completion of the separate full authenticated desktop/mobile
and logout production checklist.

## Account model (implemented; introduced 2026-09-01)

The deployed account model upgrades the legacy single owner into one `ADMIN` account and
adds account-scoped `USER` accounts. Migration `20260901_0030` backfills the
legacy owner and private rows; it is already included in the production
migration chain, whose current head is `20260927_0033`.

- The operator provisions the only administrator with
  `python -m scripts.owner_auth provision --email <admin-email>` and enters a
  strong password interactively. The repository never contains the password.
- An authorized deployment sets `ADMIN_EMAIL` and `ADMIN_PASSWORD` for the
  migration container. PostgreSQL stores only an HMAC-derived configuration
  digest alongside the Argon2id password hash. An unchanged pair is idempotent
  and does not overwrite a password changed in Account & security. Changing
  either deployment value causes the next migration run to synchronize the
  administrator and revoke prior sessions. Only the first temporary password
  may use the bounded six-character bootstrap exception; later changed
  passwords use the normal minimum-length policy.
- New users authenticate with normalized email plus password. Registration is
  controlled by `CLOSED`, `INVITE_ONLY` or `OPEN`; invitations are one-time and
  stored as digests. New registrations are `USER`, not administrators.
- Every private resource is filtered by the server-authenticated `User.id`.
  Share remains a separate token-scoped, read-only capability and Offline is a
  browser-local snapshot boundary.
- Sessions remain opaque HttpOnly cookies with 48-hour sliding inactivity,
  device independence, same-origin mutation checks and global revocation after
  password change. Password reset requires configured SMTP or an administrator
  generated reset grant.

The remaining sections below describe the original Release-N owner contract;
where they conflict, the current implementation above and the code are the
authority. Browser acceptance against the upgraded deployment is `NOT VERIFIED`.

Release N protects Chat Reader business content with one owner password and
server-side, per-device sessions. It deliberately establishes a `principal_id`
request context and an `AuthProvider` boundary, but it does not implement
accounts, registration, roles, tenants, email recovery, OAuth or other
multi-user features.

## Credential and session model

- The only principal is the non-editable logical owner, `owner`.
- The owner password is stored only as an Argon2id hash in `auth_principals`.
  It is provisioned or reset through `python -m scripts.owner_auth` in the API
  deployment environment, which reads the password from an interactive terminal
  and never prints it.
- A successful login creates a fresh opaque random session token. The browser
  receives it only in the `chat_reader_session` cookie (`HttpOnly`, `Path=/`,
  `SameSite=Lax`, and `Secure` in production). JavaScript, URLs, localStorage
  and sessionStorage never receive the token.
- PostgreSQL stores only an HMAC-SHA-256 token digest, the owner principal,
  credential version, creation time, last activity time and revocation time.
  The HMAC key is the deployment-only `AUTH_SESSION_SECRET` and is never stored
  in repository configuration or diagnostic output.
- Sessions expire at exactly 48 hours of server-side inactivity. Authenticated
  business requests refresh `last_activity_at` no more often than the configured
  5-15 minute activity-touch interval. Device activity is therefore independent:
  using one browser does not extend another browser's session.
- Logout revokes only the current session. Password changes increment the owner
  credential version and revoke every session, including the current device.
  The browser must then log in with the new password.

## Protection boundary

FastAPI applies a default-deny authentication middleware to every route except
the explicit infrastructure/auth allowlist: public health, login, session
status, logout, the separately protected loopback diagnostics route and the
token-scoped `/api/shared/{token}/*` capability surface. A missing, malformed,
expired, revoked or unverifiable owner cookie returns `401`; an authentication
database error returns a fail-closed `503`. Share APIs remain capability
authorized: a default Share is public-by-link, while an optional Share
password is verified separately and issues only a Share-scoped unlock cookie.
Owner application APIs, private attachment content, export downloads, offline
package downloads and import/job business APIs remain owner-session protected.

**Reader web origins (source contract).** Login and unsafe web requests require
one `Origin` matching the origin of `PUBLIC_WEB_BASE_URL` or an explicitly
configured `PUBLIC_WEB_ORIGIN_ALIASES` entry. Unset or empty means primary only;
the primary URL still generates absolute share, invitation, verification and
reset links. The legacy HTTP development primary is supported.

Aliases are comma-separated **HTTPS origins of this same Reader instance**:
ASCII/Punycode host (or IP literal) and optional port, with no trailing slash,
wildcard, credentials, path, query or fragment. Invalid entries fail settings
validation. Compare the whole origin (ASCII scheme/host case-insensitive);
the browser's serialized form of a configured origin is accepted, including
omission of an explicit default port. An absent, opaque (`null`), multiple or
unlisted origin is not trusted. Neither `Host`, forwarded headers nor CORS
origins add trust. `app.core.web_origins.match_web_origin(settings, origin)`
returns the browser-serialized origin derived from trusted configuration on a
match, never the header or the raw config spelling; otherwise it returns `None`.
For example, configuring `HTTPS://MixedCase:443` returns `https://mixedcase`,
suitable for a literal comparison with `window.location.origin`.

This authorizes an origin, **not** a user or plugin. Session and presence
cookies remain host-only: signing in on one hostname does not sign in another.
Device RPCs under `/api/extension/v1/` retain their separate origin and grant
checks. Admin update writes repeat the web-origin check and require a valid
root administrator session, but do not impose a recent-login window. Explicit
user confirmation and the host updater's independent signed-operation gates
remain required. The host updater still checks its enrolled primary origin and
configuration fingerprint. When the updater is enabled, enforce
its maintenance fence on every Reader hostname. Serve `/__updates/` on any
alias used to monitor updates: its host-only ticket will not follow a redirect
to another hostname. Configuration changes on enrolled installations follow
the [updater contract](ONLINE_UPDATES.md).

Authentication responses and authenticated requests' responses are
non-cacheable. `/api/health` stays a coarse public infrastructure
endpoint; detailed diagnostics remains outside the browser password boundary and
is protected by the Release L SSH plus API-loopback operator boundary.

Next's proxy redirects a browser with no owner session cookie to `/login` for
private pages, while the exact `/share/{token}` page is an explicit public
exception. The API remains the authorization authority for all Share data and
resources. A Share capability token is never copied into a login
`return_to`; a successful owner login returns only a safe same-origin internal
destination.

## PWA and offline boundary

The offline shell and static login assets may remain cached. Business records in
Dexie and downloaded attachment bytes in the protected Cache Storage cache are
cleared on logout or when the browser learns that its session is invalid. An
offline browser may use local business data only while its last server-confirmed
session expiry is still in the future; it cannot establish or extend trust while
offline. A cached shell must therefore show the password/reconnect state rather
than reveal expired business data.

Files a user explicitly downloaded to the operating system are outside browser
session control and are not removed by logout.

## Configuration and recovery

Production startup is fail-closed: `AUTH_ENABLED=true`, a non-placeholder
`AUTH_SESSION_SECRET` of at least 32 characters, `AUTH_COOKIE_SECURE=true` and
an exact `AUTH_INACTIVITY_TIMEOUT_SECONDS=172800` are required. Development and
tests may explicitly set `AUTH_ENABLED=false`; production never falls back to
unauthenticated access.

Before an auth deployment, an operator must have both a verified owner-password
provisioning/reset path and the server's existing SSH operator access. Password
reset uses the same local CLI and revokes all sessions. The procedure never
places a password in shell history, logs, CI, documentation or Git.

Database backups may contain the Argon2id hash and revoked session metadata but
never plaintext credentials or `AUTH_SESSION_SECRET`. Disaster recovery must
provide a fresh recovery-only session secret before starting the recovered API;
this makes restored browser cookies unusable while retaining the owner password
hash for controlled re-provisioning.

## Verification

The automated matrix covers new-device gating, generic login failure, secure
cookie issuance, HMAC-only token persistence, exact inactivity boundary,
rate-limited sliding activity, device independence, logout/replay rejection,
global password-change invalidation, cross-origin mutation denial, Share and
artifact default protection, PWA cache clearing and fresh-secret restore safety.
Production acceptance additionally uses a disposable browser profile and no
sensitive test content.
