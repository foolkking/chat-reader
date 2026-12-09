"""Anonymous, read-only GitHub Latest channel for the Reader extension.

The only application entry point is get_extension_release() (sync; no request
context). The verified bytes and anti-rollback/equivocation high-water mark
are per-process/per-source; a restart or source change starts cold. No disk,
database, device, per-domain or cross-worker state is used.
GitHub's asset digests are integrity checks, not independent signatures.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx

from app.services.extension_template import MAX_ZIP, validate_neutral_template

_DEFAULT_REPO = "foolkking/chat-intelligent-ui-exporter"
_DEFAULT_ID = 1467613185
_WORKFLOW = ".github/workflows/reader-contract.yml"
_ASSET_HOSTS = frozenset({"release-assets.githubusercontent.com", "objects.githubusercontent.com"})
_FRESH_SECONDS = 15 * 60
_RETRY_SECONDS = 5 * 60
_TOTAL_SECONDS = 25
_TOTAL_BYTES = 6 * 1024**2
_MAX_JSON = 512 * 1024
_MAX_TAGS = 8  # Matches the publishing workflow's annotated-tag limit.
_MAX_REQUESTS = 10 + _MAX_TAGS  # repo/latest/ref/workflow/run/jobs + two assets with at most one hop each
_MAX_ID = 2**63 - 1
_PART = r"(?:0|[1-9][0-9]{0,4})"
_VERSION = re.compile(rf"{_PART}(?:\.{_PART}){{0,3}}")
_RECEIPT = re.compile(r"Reader-CI: ([1-9][0-9]{0,18})/([1-9][0-9]{0,18}) ([0-9a-fA-F]{40})")
_STEP = "Verified neutral SHA-256 "


class ReleaseFeedError(Exception):
    """Local reason code only. Never propagate upstream bodies, URLs or headers."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


ExtensionReleaseError = ReleaseFeedError


def _need(ok, code="release_unverified"):
    if not ok:
        raise ReleaseFeedError(code)


def _id(value):
    _need(type(value) is int and 0 < value <= _MAX_ID)
    return value


def _rank(version):
    _need(isinstance(version, str) and _VERSION.fullmatch(version))
    parts = tuple(map(int, version.split(".")))
    _need(any(parts) and max(parts) <= 65535)
    return parts + (0,) * (4 - len(parts))


def _source() -> tuple[str, int]:
    """Operator-only pair: do not learn a fork's immutable ID from its mutable name."""
    repo = os.environ.get("READER_EXTENSION_RELEASE_REPOSITORY")
    rid = os.environ.get("READER_EXTENSION_RELEASE_REPOSITORY_ID")
    if repo is None and rid is None:
        return _DEFAULT_REPO, _DEFAULT_ID
    _need(repo and rid and re.fullmatch(
        r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9_.-]{1,100}", repo
    ) and repo.split("/")[1] not in {".", ".."} and re.fullmatch(r"[1-9][0-9]{0,18}", rid),
          "invalid_feed_config")
    repo, repo_id = repo.lower(), int(rid)
    _need(repo_id <= _MAX_ID and (repo == _DEFAULT_REPO) == (repo_id == _DEFAULT_ID), "invalid_feed_config")
    return repo, repo_id


@dataclass(frozen=True, slots=True)
class ExtensionRelease:
    version: str
    archive: bytes = field(repr=False)
    sha256: str
    source_sha: str
    run_id: int
    run_attempt: int
    verified_at: datetime
    archive_asset_id: int = field(repr=False)
    checksum_asset_id: int = field(repr=False)
    stale: bool = False
    stale_reason: str | None = None


def _cdn(url):
    # Validate *before* handing Location to an HTTP URL parser/normalizer.
    _need(isinstance(url, str) and 0 < len(url) <= 8192 and
          all(33 <= ord(c) <= 126 for c in url) and "\\" not in url and "#" not in url,
          "redirect_rejected")
    try:
        p = urlsplit(url)
    except ValueError:
        raise ReleaseFeedError("redirect_rejected") from None
    _need(p.scheme == "https" and p.netloc in _ASSET_HOSTS and p.path.startswith("/")
          and not p.path.startswith("//"), "redirect_rejected")
    return url


def _distinct_object(pairs):
    result = dict(pairs)
    _need(len(result) == len(pairs))
    return result


class _GitHub:
    """Single refresh budget. Ignore payload URLs and never use a client cookie jar."""

    def __init__(self, transport, repo):
        self.transport = transport
        self.base = "https://api.github.com/repos/" + repo
        self.remaining = _TOTAL_BYTES
        self.requests = 0

    async def _get(self, path, limit, *, asset=False):
        _need(self.remaining > 0, "feed_limit")
        url = self.base + path
        for hop in range(2):
            self.requests += 1
            _need(self.requests <= _MAX_REQUESTS, "feed_limit")
            headers = {"Accept-Encoding": "identity", "User-Agent": "Reader-Extension-Feed/1",
                       "Accept": "application/octet-stream" if asset else "application/vnd.github+json"}
            if not hop:
                headers["X-GitHub-Api-Version"] = "2022-11-28"
            # Bare transport: no proxies, netrc, redirects, auth, cookies, referer
            # or high-level HTTP client logging of a signed CDN query string.
            req = httpx.Request("GET", url, headers=headers, extensions={
                "timeout": httpx.Timeout(5, connect=3).as_dict()})
            res = await self.transport.handle_async_request(req)
            try:
                if res.status_code in (301, 302, 303, 307, 308):
                    locations = res.headers.get_list("location")
                    _need(asset and hop == 0 and len(locations) == 1, "redirect_rejected")
                    url = _cdn(locations[0])
                    continue
                _need(res.status_code == 200, "feed_unavailable")
                _need(res.headers.get("content-encoding", "identity").lower() == "identity", "feed_limit")
                cap = min(limit, self.remaining)
                size = res.headers.get("content-length")
                if size is not None:
                    _need(re.fullmatch(r"[0-9]{1,10}", size) and int(size) <= cap, "feed_limit")
                data = bytearray()
                async for chunk in res.aiter_raw():
                    _need(len(chunk) <= cap - len(data), "feed_limit")
                    data.extend(chunk)
                _need(size is None or int(size) == len(data))
                self.remaining -= len(data)
                return bytes(data)
            finally:
                await res.aclose()
        raise ReleaseFeedError("redirect_rejected")

    async def doc(self, path):
        raw = await self._get(path, _MAX_JSON)
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_distinct_object)
        _need(isinstance(data, dict))
        return data

    async def asset(self, row):
        size = row["size"]
        _need(size <= self.remaining, "feed_limit")  # Don't even open a known-over-budget download.
        data = await self._get(f"/releases/assets/{_id(row['id'])}", size, asset=True)
        _need(len(data) == size and row["digest"] == "sha256:" + hashlib.sha256(data).hexdigest())
        return data


def _repository(row, source):
    name, rid = source
    _need(_id(row["id"]) == rid and row["full_name"].lower() == name
          and row.get("private", False) is False and row.get("visibility", "public") == "public", "source_mismatch")


async def _tag_commit(api, tag):
    ref = await api.doc("/git/ref/tags/" + tag)
    _need(ref["ref"] == "refs/tags/" + tag)
    obj, seen = ref["object"], set()
    while True:
        sha = obj["sha"]
        _need(isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{40}", sha))
        if obj["type"] == "commit":
            return sha
        _need(obj["type"] == "tag" and len(seen) < _MAX_TAGS and sha not in seen)
        seen.add(sha)
        annotated = await api.doc("/git/tags/" + sha)
        _need(annotated["sha"] == sha)
        obj = annotated["object"]


def _one(rows):
    _need(len(rows) == 1)
    return rows[0]


def _success(row):
    return row.get("status") == "completed" and row.get("conclusion") == "success"


def _successful_job(jobs, name, run_id, attempt, sha):
    job = _one([j for j in jobs if j["name"] == name])
    # GitHub's Job schema requires run_id and head_sha but marks run_attempt
    # optional. Membership comes from the exact-attempt jobs endpoint, NEVER
    # the unscoped/latest jobs list. Reject a contradictory or null attempt.
    _need(_success(job) and _id(job["run_id"]) == run_id and job["head_sha"] == sha
          and ("run_attempt" not in job or _id(job["run_attempt"]) == attempt), "ci_not_successful")
    return job


async def _ci_pin(api, source, release, tag):
    body = release["body"]
    _need(isinstance(body, str))
    marker = _one([s for s in body.splitlines()
                   if s.lstrip().lower().startswith("reader-ci:")])
    match = _RECEIPT.fullmatch(marker)
    _need(match)
    run_id, attempt, sha = _id(int(match[1])), _id(int(match[2])), match[3].lower()
    # The publisher writes the commit, NOT a moving default branch. A matching
    # target_commitish alone is not a tag proof: independently peel the ref.
    _need(release["target_commitish"] == sha and await _tag_commit(api, tag) == sha)

    # Check the CURRENT run too: an earlier green attempt cannot bless a
    # release while its publication job or a subsequent rerun is incomplete.
    path = f"/actions/runs/{run_id}"
    run = await api.doc(path)
    _repository(run["repository"], source)
    _repository(run["head_repository"], source)
    _need(_id(run["id"]) == run_id and _id(run["run_attempt"]) == attempt and run["event"] == "push"
          and run["path"] in {_WORKFLOW, _WORKFLOW + "@refs/tags/" + tag}
          and run["head_sha"] == sha and run["head_branch"] in {tag, "refs/tags/" + tag})
    _need(_success(run), "ci_not_successful")
    workflow = await api.doc("/actions/workflows/reader-contract.yml")
    _need(workflow["path"] == _WORKFLOW and _id(workflow["id"]) == _id(run["workflow_id"]))
    page = await api.doc(f"{path}/attempts/{attempt}/jobs?per_page=100")
    jobs = page["jobs"]
    _need(isinstance(jobs, list) and 0 < len(jobs) <= 100 and _id(page["total_count"]) == len(jobs))
    # A run can conclude success with a skipped release job. That isn't a
    # successful publication from the tag workflow either.
    _successful_job(jobs, "release", run_id, attempt, sha)
    job = _successful_job(jobs, "test", run_id, attempt, sha)
    step = _one([s for s in job["steps"] if s["name"].startswith(_STEP)])
    pin = step["name"][len(_STEP):]
    _need(_success(step) and re.fullmatch("[0-9a-f]{64}", pin), "ci_not_successful")
    return run_id, attempt, sha, pin


def _asset_row(rows, name, cap):
    row = _one([r for r in rows if r["name"] == name])
    _need(row["state"] == "uploaded" and _id(row["id"]) and _id(row["size"]) <= cap
          and isinstance(row["digest"], str) and re.fullmatch("sha256:[0-9a-f]{64}", row["digest"]))
    return row


async def _candidate(api, source, previous, validate):
    repo = await api.doc("")
    _repository(repo, source)
    _need(repo["private"] is False, "source_mismatch")
    release = await api.doc("/releases/latest")
    tag = release["tag_name"]
    _need(release["draft"] is False and release["prerelease"] is False
          and isinstance(release.get("published_at"), str) and release["published_at"]
          and isinstance(tag, str) and tag.startswith("reader-v"), "stable_release_unavailable")
    version = tag[len("reader-v"):]
    rank = _rank(version)
    if previous is not None:
        old_rank = _rank(previous.version)
        _need(rank >= old_rank, "version_rollback")
        _need(rank != old_rank or version == previous.version, "version_conflict")
    name = f"chat-reader-{version}.zip"
    rows = release["assets"]
    _need(isinstance(rows, list) and len(rows) == 2)
    archive = _asset_row(rows, name, MAX_ZIP)
    checksum = _asset_row(rows, name + ".sha256", 256)
    _need(archive["id"] != checksum["id"])
    same_version = previous is not None and version == previous.version
    if same_version:
        _need(archive["digest"] == "sha256:" + previous.sha256 and archive["size"] == len(previous.archive),
              "version_conflict")
    run, attempt, sha, pin = await _ci_pin(api, source, release, tag)
    _need(archive["digest"] == "sha256:" + pin)
    # Exact package-reader.cjs output: lowercase hex, two spaces, basename, LF.
    _need(await api.asset(checksum) == f"{pin}  {name}\n".encode("ascii"))
    if (same_version and (sha, run, attempt, archive["id"], checksum["id"]) ==
            (previous.source_sha, previous.run_id, previous.run_attempt,
             previous.archive_asset_id, previous.checksum_asset_id)):
        # Identical provenance, current CI pin AND freshly downloaded receipt.
        # These exact immutable bytes already passed the local manifest gate.
        return replace(previous, verified_at=datetime.now(timezone.utc))
    data = await api.asset(archive)  # checks the *actual* bytes against asset.digest
    try:
        validate(data, version)
    except ValueError:
        raise ReleaseFeedError("template_incompatible") from None
    return ExtensionRelease(version, data, pin, sha, run, attempt, datetime.now(timezone.utc),
                            archive["id"], checksum["id"])


def _transport():
    return httpx.AsyncHTTPTransport(verify=True, trust_env=False, retries=0)


class _Feed:
    def __init__(self, source, *, transport=_transport, validate=validate_neutral_template):
        self.source, self.transport, self.validate = source, transport, validate
        self.lock = threading.Lock()
        self.flight = None
        self.flight_timed_out = False  # Lock-protected, terminal for this flight.
        self.next_check = self.deadline = 0.
        self.verified = self.error = None

    async def _fetch(self, deadline, previous):
        async with asyncio.timeout(max(0., deadline - time.monotonic())):
            async with self.transport() as transport:
                return await _candidate(_GitHub(transport, self.source[0]), self.source, previous, self.validate)

    def _refresh(self, flight, deadline, previous):
        candidate, error = None, "feed_unavailable"
        try:
            candidate = asyncio.run(self._fetch(deadline, previous))
            error = None
        except ReleaseFeedError as exc:
            error = exc.code
        except (TimeoutError, httpx.TimeoutException):
            error = "feed_timeout"
        except (httpx.HTTPError, OSError):
            error = "feed_unavailable"
        except (KeyError, AttributeError, TypeError, ValueError, RecursionError):
            error = "release_unverified"
        except Exception:
            # Don't retain exceptions/tracebacks containing upstream data.
            error = "feed_unavailable"
        finally:
            with self.lock:
                now = time.monotonic()
                if self.flight_timed_out or now >= deadline:
                    error = "feed_timeout"
                if candidate is not None and error is None:
                    self.verified = candidate
                self.error = error
                self.next_check = now + (_RETRY_SECONDS if error else _FRESH_SECONDS)
                self.flight = None
                flight.set()

    def _result(self, error):
        if self.verified is None:
            raise ReleaseFeedError(error or "feed_unavailable")
        return replace(self.verified, stale=True, stale_reason=error) if error else self.verified

    def get(self):
        with self.lock:
            now = time.monotonic()
            if now < self.next_check:
                return self._result(self.error)
            if self.flight is not None:
                # FastAPI sync routes share AnyIO worker slots with login and
                # other business requests. Never reserve a second waiting slot.
                self.flight_timed_out = self.flight_timed_out or now >= self.deadline
                return self._result("feed_timeout" if self.flight_timed_out else "feed_checking")
            self.flight = threading.Event()
            self.flight_timed_out = False
            self.deadline = now + _TOTAL_SECONDS
            # One worker even if the OS resolver stalls past the deadline.
            # Only its initiator waits; late results cannot promote.
            try:
                threading.Thread(target=self._refresh, args=(self.flight, self.deadline, self.verified),
                                 name="reader-release-feed", daemon=True).start()
            except RuntimeError:
                self.flight = None
                self.error = "feed_unavailable"
                self.next_check = time.monotonic() + _RETRY_SECONDS
                return self._result(self.error)
            flight, deadline = self.flight, self.deadline
        flight.wait(max(0., deadline - time.monotonic()))
        with self.lock:
            if not flight.is_set():
                # Event.wait and a coarse monotonic clock may straddle a tick
                # (GetTickCount64 on Windows). Once we report a wait timeout,
                # no follower may return checking and no late worker may promote
                # a candidate, even while that clock still precedes deadline.
                self.flight_timed_out = True
                return self._result("feed_timeout")
            return self._result(self.error)


_default_lock = threading.Lock()
_default_feed: _Feed | None = None


def get_extension_release() -> ExtensionRelease:
    """Return a verified neutral template, or raise ReleaseFeedError (no trusted copy).

    Refresh on demand after 15 minutes; back off for 5 minutes after failure.
    Only the initiating caller waits. During a check or after failure an old
    copy is explicitly stale; a concurrent cold caller gets code feed_checking.
    Call from a sync route/worker, not directly on the application's event loop.
    """
    global _default_feed
    source = _source()
    with _default_lock:
        if _default_feed is None or _default_feed.source != source:
            _default_feed = _Feed(source)
        feed = _default_feed
    return feed.get()
