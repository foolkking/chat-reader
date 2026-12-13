"""Release-channel protocol tests. All HTTP responses are synthetic, including CDN hops."""
import asyncio
import hashlib
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError
from types import SimpleNamespace

import httpx
import pytest

from app.services import extension_release_feed as feed


def digest(data):
    return hashlib.sha256(data).hexdigest()


class GitHub:
    source = ("example/reader-plugin", 73001)
    base = "https://api.github.com/repos/" + source[0]
    cdn = "https://release-assets.githubusercontent.com/github-production-release-asset/example?sig=fixture"
    sha = "a" * 40
    run_path = "/actions/runs/73002"
    jobs_path = run_path + "/attempts/2/jobs?per_page=100"
    workflow_path = "/actions/workflows/reader-contract.yml"

    def __init__(self):
        self.calls, self.checked, self.hook = [], [], None
        self.publish()

    def publish(self, version="0.3.22", archive=b"neutral:fixture"):
        self.tag, self.filename = "reader-v" + version, f"chat-reader-{version}.zip"
        self.ref_path = "/git/ref/tags/" + self.tag
        pin = digest(archive)
        self.receipt = f"{pin}  {self.filename}\n".encode()
        self.side = dict(name=self.filename + ".sha256", id=73004, size=len(self.receipt),
                         digest="sha256:" + digest(self.receipt), state="uploaded")
        self.zip = dict(name=self.filename, id=73003, size=len(archive), digest="sha256:" + pin,
                        state="uploaded", browser_download_url="https://untrusted.invalid/not-followed")
        self.repo = dict(id=self.source[1], full_name=self.source[0], private=False, visibility="public")
        self.marker = f"Reader-CI: 73002/2 {self.sha}"
        self.release = dict(tag_name=self.tag, target_commitish=self.sha, draft=False,
                            prerelease=False, published_at="2026-12-09T01:02:03Z",
                            body="Description\r\n" + self.marker + "\r\n", assets=[self.side, self.zip])
        self.ref = dict(ref="refs/tags/" + self.tag, object=dict(type="commit", sha=self.sha))
        self.workflow = dict(id=73005, path=".github/workflows/reader-contract.yml")
        self.run = dict(id=73002, run_attempt=2, head_sha=self.sha, head_branch=self.tag, event="push",
                        path=self.workflow["path"], workflow_id=self.workflow["id"], status="completed", conclusion="success",
                        repository=self.repo.copy(), head_repository=self.repo.copy())
        self.step = dict(name="Verified neutral SHA-256 " + pin, status="completed", conclusion="success")
        self.job = dict(name="test", run_id=73002, run_attempt=2, head_sha=self.sha, status="completed",
                        conclusion="success", steps=[self.step])
        self.release_job = dict(name="release", run_id=73002, run_attempt=2, head_sha=self.sha,
                                status="completed", conclusion="success", steps=[])
        self.jobs = dict(jobs=[self.job, self.release_job], total_count=2)
        self.routes = {"": self.repo, "/releases/latest": self.release, self.ref_path: self.ref,
                       self.run_path: self.run, self.workflow_path: self.workflow, self.jobs_path: self.jobs,
                       "/releases/assets/73003": (302, {"Location": self.cdn}, b""),
                       "/releases/assets/73004": self.receipt, self.cdn: archive}

    async def respond(self, req):
        self.calls.append(req)
        url = str(req.url)
        key = url[len(self.base):] if url.startswith(self.base) else url
        if self.hook:
            await self.hook(key)
        obj = self.routes[key]
        status, headers = 200, {}
        if isinstance(obj, tuple):
            status, headers, obj = obj
        if isinstance(obj, dict):
            obj = json.dumps(obj).encode()
        # Set-Cookie must never affect subsequent requests, even to the API host.
        return httpx.Response(status, headers={"set-cookie": "fixture=private; Path=/", **headers},
                              stream=httpx.ByteStream(obj))

    def validate(self, archive, version):
        self.checked.append((archive, version))
        if not archive.startswith(b"neutral:"):
            raise ValueError("fixture validator rejected")

    def service(self, *, production_validator=False):
        kwargs = {} if production_validator else {"validate": self.validate}
        return feed._Feed(self.source, transport=lambda: httpx.MockTransport(self.respond), **kwargs)


@pytest.fixture
def gh():
    return GitHub()


def failed(service, code=None):
    with pytest.raises(feed.ReleaseFeedError) as caught:
        service.get()
    if code:
        assert caught.value.code == code
    assert str(caught.value) == caught.value.code
    assert "http" not in str(caught.value)


def expire(service):
    # Don't sleep for the production TTL, and don't change the previous pin.
    with service.lock:
        service.next_check = 0.


def test_verified_exact_attempt_gets_no_business_data_and_no_env_auth(gh, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "fixture-do-not-send")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid")
    # A matching target_commitish does not replace peeling a nested annotated tag.
    gh.ref["object"] = {"type": "tag", "sha": "b" * 40}
    for old, new, kind in [("b", "c", "tag"), ("c", "a", "commit")]:
        gh.routes["/git/tags/" + old * 40] = {"sha": old * 40, "object": {"type": kind, "sha": new * 40}}
    service = gh.service()
    result = service.get()
    assert (result.version, result.archive, result.sha256) == ("0.3.22", b"neutral:fixture", digest(b"neutral:fixture"))
    assert (result.stale, result.stale_reason, result.run_id, result.run_attempt, result.source_sha) == (
        False, None, 73002, 2, gh.sha)
    assert result.verified_at.tzinfo is not None
    assert gh.checked == [(result.archive, result.version)]
    with pytest.raises(FrozenInstanceError):
        result.stale = True
    assert "neutral:fixture" not in repr(result)
    count = len(gh.calls)
    assert service.get() is result and len(gh.calls) == count
    assert [str(r.url) for r in gh.calls] == [
        gh.base + x for x in ("", "/releases/latest", gh.ref_path, "/git/tags/" + "b" * 40,
                              "/git/tags/" + "c" * 40, gh.run_path, gh.workflow_path, gh.jobs_path,
                              "/releases/assets/73004", "/releases/assets/73003")
    ] + [gh.cdn]
    assert 895 < service.next_check - time.monotonic() <= 900
    for r in gh.calls:
        assert r.method == "GET" and r.content == b""
        assert set(r.headers) <= {"host", "accept", "user-agent", "accept-encoding", "x-github-api-version"}
        assert r.headers["accept-encoding"] == "identity"
        assert 0 < max(r.extensions["timeout"].values()) <= 5


@pytest.mark.parametrize("where,key,value", [
    ("repo", "private", True), ("repo", "visibility", "internal"), ("repo", "id", 7),
    ("repo", "full_name", "example/other"), ("release", "draft", True), ("release", "prerelease", True),
    ("release", "published_at", None), ("release", "tag_name", "v0.3.22"),
    ("release", "target_commitish", "main"), ("release", "target_commitish", "b" * 40),
    ("ref", "ref", "refs/heads/reader-v0.3.22"), ("ref", "object", {"type": "commit", "sha": "f"*40}),
    ("ref", "object", {"type": "tree", "sha": "a"*40}),
    ("release", "body", "checksums: " + "a"*64),
    ("release", "body", f"Reader-CI: 73002/2 {'a'*40}\n Reader-CI: bad"),
    ("release", "body", f"Reader-CI: 73002/2 {'a'*40} extra"),
    ("run", "event", "pull_request"), ("run", "path", ".github/workflows/unrelated.yml"),
    ("run", "workflow_id", 4), ("workflow", "path", ".github/workflows/other.yml"),
    ("run", "path", ".github/workflows/reader-contract.yml@refs/heads/main"),
    ("run", "head_branch", "main"), ("run", "id", 8), ("run", "run_attempt", 1),
    ("run", "repository", {"full_name": GitHub.source[0], "id": 9}),
    ("run", "repository", {"full_name": GitHub.source[0], "id": GitHub.source[1], "private": True}),
    ("run", "head_repository", {"full_name": GitHub.source[0], "id": 9}),
    ("run", "head_sha", "e"*40), ("run", "status", "in_progress"), ("run", "conclusion", "failure"),
    ("jobs", "total_count", 101), ("job", "name", "publish"), ("job", "run_attempt", 1),
    ("job", "run_id", 8), ("job", "head_sha", "b"*40), ("job", "status", "queued"),
    ("job", "conclusion", "failure"), ("step", "name", "Verify checksum"),
    ("release_job", "name", "different"), ("release_job", "conclusion", "skipped"),
    ("release_job", "status", "in_progress"), ("release_job", "run_attempt", 1),
    ("step", "name", "Verified neutral SHA-256 " + "f"*64),
    ("step", "name", "Verified neutral SHA-256 " + "F"*64),
    ("step", "status", "in_progress"), ("step", "conclusion", "skipped"),
    ("zip", "state", "new"), ("zip", "digest", None), ("zip", "size", True),
    ("zip", "size", feed.MAX_ZIP + 1), ("side", "digest", "sha256:" + "0"*64),
    ("side", "name", "SHA256SUMS"), ("side", "id", 73003),
])
def test_rejects_incomplete_or_unrelated_evidence(gh, where, key, value):
    getattr(gh, where)[key] = value
    service = gh.service()
    failed(service)
    assert service.verified is None and not gh.checked


@pytest.mark.parametrize("version", ["", "0", "0.0.0.0", "01.1", "1.00", "1.65536", "99999", "0.1.2.3.4",
                                      "1.0-beta", "1.0+1", "１２.1", "../other"])
def test_not_a_chrome_manifest_version(gh, version):
    gh.publish(version)
    failed(gh.service())
    assert len(gh.calls) == 2


@pytest.mark.parametrize("what", ["duplicate-asset", "extra-checksum", "duplicate-step", "wrong-job", "duplicate-marker", "tag-cycle",
                                  "wrong-tag-object", "duplicate-json-key"])
def test_no_ambiguous_or_detached_proof(gh, what):
    if what == "duplicate-asset":
        gh.release["assets"].append(gh.zip.copy())
    elif what == "extra-checksum":
        gh.release["assets"].append(dict(gh.side, name="SHA256SUMS.sig"))
    elif what == "duplicate-step":
        gh.job["steps"].append(gh.step.copy())
    elif what == "wrong-job":
        gh.jobs["jobs"][1].update(steps=[gh.step], status="completed", conclusion="success")
        gh.job["steps"] = [{"name": "Retain neutral reference checksum", "status": "completed", "conclusion": "success"}]
    elif what == "duplicate-marker":
        gh.release["body"] += gh.marker
    elif what in {"tag-cycle", "wrong-tag-object"}:
        obj = {"type": "tag", "sha": "b"*40}
        gh.ref["object"] = obj
        gh.routes["/git/tags/" + "b"*40] = {"sha": ("b" if what == "tag-cycle" else "c")*40, "object": obj}
    else:
        gh.routes[""] = b'{"id":7,' + json.dumps(gh.repo).encode()[1:]
    failed(gh.service())
    assert len(gh.calls) == {"duplicate-asset": 2, "extra-checksum": 2, "duplicate-step": 6, "wrong-job": 6,
                             "duplicate-marker": 2, "tag-cycle": 4, "wrong-tag-object": 4,
                             "duplicate-json-key": 1}[what]
    assert not any("/releases/assets/" in str(r.url) for r in gh.calls)
    assert not gh.checked


@pytest.mark.parametrize("receipt", ["wrong-name", "one-space", "multiple", "uppercase", "no-lf"])
def test_same_hash_in_wrong_checksum_format_is_not_evidence(gh, receipt):
    original = gh.receipt
    wrong = {"wrong-name": original.replace(b"chat-reader", b"fake-reader"),
             "one-space": original.replace(b"  ", b" "), "multiple": original + original,
             "uppercase": original[:64].upper() + original[64:], "no-lf": original[:-1]}[receipt]
    gh.routes["/releases/assets/73004"] = wrong
    gh.side.update(size=len(wrong), digest="sha256:" + digest(wrong))
    failed(gh.service())
    assert not any(str(r.url) == gh.cdn for r in gh.calls)


def test_exact_attempt_route_works_when_optional_job_attempt_field_absent(gh):
    del gh.job["run_attempt"], gh.release_job["run_attempt"]
    service = gh.service()
    assert service.get().run_attempt == 2
    assert any(str(r.url) == gh.base + gh.jobs_path for r in gh.calls)
    expire(service)
    gh.job["run_attempt"] = None  # Present, invalid, not the optional omission.
    assert service.get().stale
    expire(service)
    del gh.job["run_attempt"], gh.job["head_sha"]  # head_sha is mandatory even on this route.
    assert service.get().stale


def test_revalidation_rechecks_entire_proof_and_receipt_but_not_unchanged_archive(gh):
    service = gh.service()
    old = service.get()
    assert len(gh.calls) == 9  # 6 metadata, checksum, ZIP asset endpoint and its CDN redirect.
    gh.calls.clear()
    expire(service)
    confirmed = service.get()
    assert [str(r.url) for r in gh.calls] == [gh.base + key for key in (
        "", "/releases/latest", gh.ref_path, gh.run_path, gh.workflow_path, gh.jobs_path, "/releases/assets/73004")]
    assert not confirmed.stale and confirmed.archive is old.archive and confirmed.sha256 == old.sha256
    assert confirmed.verified_at >= old.verified_at
    assert gh.checked == [(old.archive, old.version)]  # No second decompression.


@pytest.mark.parametrize("change", ["repo-id", "tag-moved", "ci-pending", "ci-pin", "sidecar-bytes", "zip-size"])
def test_cached_bytes_do_not_substitute_for_current_public_evidence(gh, change):
    service = gh.service()
    old = service.get()
    gh.calls.clear()
    if change == "repo-id":
        gh.repo["id"] += 1
    elif change == "tag-moved":
        gh.ref["object"]["sha"] = "d" * 40
    elif change == "ci-pending":
        gh.run.update(status="in_progress", conclusion=None)
    elif change == "ci-pin":
        gh.step["name"] = "Verified neutral SHA-256 " + "f" * 64
    elif change == "sidecar-bytes":
        gh.routes["/releases/assets/73004"] = gh.receipt[:-1] + b"!"
    else:
        gh.zip["size"] += 1
    expire(service)
    result = service.get()
    assert result.stale and result.stale_reason and service.verified is old
    assert result.archive is old.archive and result.verified_at == old.verified_at
    assert not any(str(r.url) in (gh.cdn, gh.base + "/releases/assets/73003") for r in gh.calls)
    assert len(gh.checked) == 1


@pytest.mark.parametrize("change", ["archive-id", "sidecar-id", "attempt", "commit"])
def test_changed_asset_or_ci_identity_requires_full_download_and_validation(gh, change):
    service = gh.service()
    old = service.get()
    gh.calls.clear()
    if change in {"archive-id", "sidecar-id"}:
        row = gh.zip if change == "archive-id" else gh.side
        old_id = row["id"]
        row["id"] += 100
        gh.routes[f"/releases/assets/{row['id']}"] = gh.routes.pop(f"/releases/assets/{old_id}")
    elif change == "attempt":
        for row in (gh.run, gh.job, gh.release_job):
            row["run_attempt"] = 3
        gh.release["body"] = f"Reader-CI: 73002/3 {gh.sha}"
        gh.routes[gh.jobs_path.replace("/attempts/2/", "/attempts/3/")] = gh.routes.pop(gh.jobs_path)
    else:
        sha = "c" * 40
        gh.ref["object"]["sha"] = gh.release["target_commitish"] = sha
        gh.run["head_sha"] = gh.job["head_sha"] = gh.release_job["head_sha"] = sha
        gh.release["body"] = f"Reader-CI: 73002/2 {sha}"
    expire(service)
    result = service.get()
    assert not result.stale and result.sha256 == old.sha256 and result.archive == old.archive
    assert str(gh.calls[-1].url) == gh.cdn and len(gh.calls) == 9 and len(gh.checked) == 2


@pytest.mark.parametrize("url", [
    "http://release-assets.githubusercontent.com/a", "https://release-assets.githubusercontent.com.evil.test/a",
    "https://release-assets.githubusercontent.com@127.0.0.1/a", "https://user@release-assets.githubusercontent.com/a",
    "https://release-assets.githubusercontent.com:443/a", "https://release-assets.githubusercontent.com./a",
    "https://release-assets.githubusercontent.com/a#frag", "//release-assets.githubusercontent.com/a",
    "https://release-assets.githubusercontent.com%2f.evil.test/a", "https://api.github.com/repos/example/else",
    "https://release-assets.githubusercontent.com\\@outside.test/a", "https://github.com/example/plugin",
])
def test_cdn_allowlist_checked_before_following(gh, url):
    gh.routes["/releases/assets/73003"] = (302, {"location": url}, b"")
    failed(gh.service(), "redirect_rejected")
    assert all(r.url.host == "api.github.com" for r in gh.calls)


def test_metadata_redirect_and_second_asset_redirect_rejected(gh):
    gh.routes[gh.cdn] = (307, {"location": "https://objects.githubusercontent.com/a"}, b"")
    failed(gh.service(), "redirect_rejected")
    assert str(gh.calls[-1].url) == gh.cdn
    gh.routes[""] = (302, {"location": gh.cdn}, b"")
    failed(gh.service(), "redirect_rejected")
    assert str(gh.calls[-1].url) == gh.base


@pytest.mark.parametrize("depth", [8, 9])
def test_bounded_annotated_tag_chain_and_both_allowed_cdn_hops(gh, depth):
    hashes = [f"{n:040x}" for n in range(1, depth + 1)]
    gh.ref["object"] = {"type": "tag", "sha": hashes[0]}
    for index, sha in enumerate(hashes):
        obj = ({"type": "tag", "sha": hashes[index + 1]} if index + 1 < depth else
               {"type": "commit", "sha": gh.sha})
        gh.routes["/git/tags/" + sha] = {"sha": sha, "object": obj}
    sidecar_cdn = "https://objects.githubusercontent.com/fixture/checksum"
    gh.routes[sidecar_cdn] = gh.receipt
    gh.routes["/releases/assets/73004"] = (307, {"location": sidecar_cdn}, b"")
    if depth == 8:
        assert not gh.service().get().stale
        assert len(gh.calls) == feed._MAX_REQUESTS == 18
        assert {r.url.host for r in gh.calls} == {"api.github.com", "objects.githubusercontent.com",
                                                   "release-assets.githubusercontent.com"}
    else:
        failed(gh.service())
        assert len(gh.calls) == 11 and not gh.checked


@pytest.mark.parametrize("response", [
    (200, {"content-length": str(feed._MAX_JSON + 1)}, b""),
    (200, {}, b" "*(feed._MAX_JSON + 1)),
    (200, {"content-encoding": "gzip"}, b"x"),
    (200, {"content-length": "NaN"}, b"x"),
])
def test_response_body_limits_before_json_decode(gh, response):
    gh.routes[""] = response
    failed(gh.service(), "feed_limit")
    assert len(gh.calls) == 1


def test_aggregate_budget_across_individually_permitted_responses(gh):
    gh.publish(archive=b"neutral:" + b"x"*(feed.MAX_ZIP - len(b"neutral:")))
    for doc in [gh.repo, gh.release, gh.run, gh.ref, gh.jobs]:
        doc["padding"] = "a"*(450*1024)
    failed(gh.service(), "feed_limit")
    assert str(gh.calls[-1].url) == gh.base + "/releases/assets/73004" and not gh.checked
    assert not any(str(r.url) in (gh.cdn, gh.base + "/releases/assets/73003") for r in gh.calls)


@pytest.mark.parametrize("change,reason", [
    ("older", "version_rollback"), ("alias", "version_conflict"), ("different", "version_conflict"),
    ("prerelease", "stable_release_unavailable"), ("404", "feed_unavailable"), ("503", "feed_unavailable"),
    ("pending", "ci_not_successful"), ("incompatible", "template_incompatible"), ("tamper", "release_unverified")
])
def test_failed_refresh_keeps_only_verified_bytes_is_explicitly_stale_and_recovers(gh, change, reason):
    service = gh.service()
    old = service.get()
    if change in {"older", "alias", "different"}:
        gh.publish({"older": "0.3.9", "alias": "0.3.22.0", "different": "0.3.22"}[change], b"neutral:replacement")
    else:
        gh.publish("0.3.23", b"bad:expanded-permissions" if change == "incompatible" else b"neutral:next")
        if change in {"404", "503"}:
            gh.routes["/releases/latest"] = (int(change), {}, b"do not disclose upstream body")
        elif change == "prerelease":
            gh.release["prerelease"] = True
        elif change == "pending":
            gh.run.update(status="in_progress", conclusion=None)
        elif change == "tamper":
            gh.routes[gh.cdn] = b"neutral:evil"
    expire(service)
    stale = service.get()
    assert (stale.stale, stale.stale_reason) == (True, reason)
    assert stale.version == old.version and stale.archive is old.archive and stale.verified_at == old.verified_at
    assert service.verified is old and not old.stale
    count = len(gh.calls)
    assert service.get() == stale and len(gh.calls) == count
    assert 295 < service.next_check - time.monotonic() <= 300
    gh.publish("0.4", b"neutral:recovered")
    expire(service)
    recovered = service.get()
    assert not recovered.stale and recovered.stale_reason is None
    assert (recovered.version, recovered.archive) == ("0.4", b"neutral:recovered")


def test_cold_error_is_not_no_update_and_default_validates_template(gh, monkeypatch):
    monkeypatch.setenv("READER_EXTENSION_RELEASE_REPOSITORY", gh.source[0])
    monkeypatch.setenv("READER_EXTENSION_RELEASE_REPOSITORY_ID", str(gh.source[1]))
    service = gh.service(production_validator=True)  # Actual ZIP gate rejects these digest-matching bytes.
    monkeypatch.setattr(feed, "_default_feed", service)
    with pytest.raises(feed.ExtensionReleaseError, match="^template_incompatible$"):
        feed.get_extension_release()
    count = len(gh.calls)
    failed(service, "template_incompatible")
    assert service.verified is None and len(gh.calls) == count
    gh.routes[""] = (503, {}, b"fixture-private-upstream-detail")
    expire(service)
    failed(service, "feed_unavailable")


@pytest.mark.parametrize("repo,rid", [
    ("other/repo", None), (None, "73001"), ("owner/..", "3"), ("owner/.", "3"), ("https://host/repo", "7"),
    ("owner/%2f..", "7"), ("a/b?auth=7", "7"), ("a@b/c", "7"), ("owner/repo", "0"),
    ("owner/repo", "01"), ("owner/repo", "9"*20), (GitHub.source[0], str(feed._DEFAULT_ID)),
    (feed._DEFAULT_REPO, "73001"), ("", ""),
])
def test_invalid_configuration_refuses_before_transport(monkeypatch, repo, rid):
    for key, val in [("READER_EXTENSION_RELEASE_REPOSITORY", repo), ("READER_EXTENSION_RELEASE_REPOSITORY_ID", rid)]:
        if val is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, val)
    with pytest.raises(feed.ReleaseFeedError, match="^invalid_feed_config$"):
        feed.get_extension_release()


def test_default_and_fork_are_independent_name_and_id_pins(monkeypatch):
    monkeypatch.delenv("READER_EXTENSION_RELEASE_REPOSITORY", raising=False)
    monkeypatch.delenv("READER_EXTENSION_RELEASE_REPOSITORY_ID", raising=False)
    assert feed._source() == ("foolkking/chat-reader", 1297627534)
    monkeypatch.setenv("READER_EXTENSION_RELEASE_REPOSITORY", "foolkking/chat-intelligent-ui-exporter")
    monkeypatch.setenv("READER_EXTENSION_RELEASE_REPOSITORY_ID", "1467613185")
    assert feed._source() == ("foolkking/chat-intelligent-ui-exporter", 1467613185)
    monkeypatch.setenv("READER_EXTENSION_RELEASE_REPOSITORY", "Example/Reader-Plugin")
    monkeypatch.setenv("READER_EXTENSION_RELEASE_REPOSITORY_ID", "73001")
    assert feed._source() == GitHub.source


def test_switching_source_starts_cold_and_never_returns_another_sources_stale_cache(gh, monkeypatch):
    private = GitHub()
    private.source = ("example/private-plugin", 75001)
    private.base = "https://api.github.com/repos/" + private.source[0]
    private.publish()
    private.repo["private"] = True
    sources = {s.source: s for s in (private, gh)}
    monkeypatch.setattr(feed, "_default_feed", None)
    create = feed._Feed

    def factory(source):
        server = sources[source]
        return create(source, transport=lambda: httpx.MockTransport(server.respond), validate=server.validate)

    monkeypatch.setattr(feed, "_Feed", factory)

    def select(server):
        monkeypatch.setenv("READER_EXTENSION_RELEASE_REPOSITORY", server.source[0])
        monkeypatch.setenv("READER_EXTENSION_RELEASE_REPOSITORY_ID", str(server.source[1]))

    select(gh)
    assert not feed.get_extension_release().stale
    select(private)
    with pytest.raises(feed.ReleaseFeedError, match="^source_mismatch$"):
        feed.get_extension_release()
    assert len(private.calls) == 1 and not private.checked
    select(gh)
    assert not feed.get_extension_release().stale and len(gh.checked) == 2


def test_network_timeout_is_a_local_code_not_upstream_exception_or_secret(gh):
    async def timeout(key):
        raise httpx.ReadTimeout("fixture-private-upstream-detail")

    gh.hook = timeout
    service = gh.service()
    failed(service, "feed_timeout")
    assert len(gh.calls) == 1 and not gh.checked


@pytest.mark.parametrize("warm,error", [(False, False), (False, True), (True, False), (True, True)])
def test_only_initiator_waits_even_when_many_sync_callers_arrive(gh, warm, error):
    service = gh.service()
    old = service.get() if warm else None
    expire(service)
    gh.calls.clear()
    entered, release = threading.Event(), threading.Event()

    async def pause(key):
        if not key:
            entered.set()
            while not release.is_set():
                await asyncio.sleep(.005)

    gh.hook = pause
    if error:
        gh.routes[""] = (429, {}, b"rate limit")
    # Only four caller slots. All 48 followers must finish BEFORE allowing the
    # network to respond; sharing one flight but occupying 48 slots would fail.
    with ThreadPoolExecutor(max_workers=4) as callers:
        leader = callers.submit(service.get)
        try:
            assert entered.wait(3)
            followers = [callers.submit(service.get) for _ in range(48)]
            for f in followers:
                if warm:
                    result = f.result(timeout=2)
                    assert result.archive is old.archive and result.stale and result.stale_reason == "feed_checking"
                else:
                    with pytest.raises(feed.ReleaseFeedError, match="^feed_checking$"):
                        f.result(timeout=2)
            assert not leader.done() and len(gh.calls) == 1
        finally:
            release.set()
        if error and not warm:
            with pytest.raises(feed.ReleaseFeedError, match="^feed_unavailable$"):
                leader.result(timeout=3)
        elif error:
            result = leader.result(timeout=3)
            assert result.stale and result.stale_reason == "feed_unavailable" and result.archive is old.archive
        else:
            assert leader.result(timeout=3) is service.verified and not service.verified.stale
    assert sum(str(r.url) == gh.base for r in gh.calls) == 1
    assert len(gh.checked) == (0 if error and not warm else 1)


def test_deadline_cancels_slow_series_even_when_individual_requests_are_fast(gh, monkeypatch):
    async def slow(key):
        await asyncio.sleep(.045)
    gh.hook = slow
    monkeypatch.setattr(feed, "_TOTAL_SECONDS", .15)
    service = gh.service()
    start = time.monotonic()
    failed(service, "feed_timeout")
    assert time.monotonic() - start < 2
    assert len(gh.calls) < 8 and not gh.checked


def test_late_validation_cannot_publish_or_start_another_flight(gh, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    service = gh.service()
    old = service.get()
    gh.publish("0.3.23", b"neutral:slow")
    def slow_validate(data, version):
        entered.set()
        assert release.wait(5)
    service.validate = slow_validate
    expire(service)
    monkeypatch.setattr(feed, "_TOTAL_SECONDS", .35)
    with ThreadPoolExecutor(max_workers=1) as callers:
        refresh = callers.submit(service.get)
        try:
            assert entered.wait(2)
            flight = service.flight
            result = refresh.result(timeout=2)
            assert result.stale_reason == "feed_timeout" and result.archive is old.archive
            count = len(gh.calls)
            assert service.get() == result and len(gh.calls) == count
        finally:
            release.set()
    assert flight.wait(2)
    assert service.verified is old and service.get().stale_reason == "feed_timeout"


@pytest.mark.parametrize("warm", [False, True])
def test_wait_timeout_is_terminal_even_before_coarse_clock_deadline(gh, monkeypatch, warm):
    service = gh.service()
    old = service.get() if warm else None
    expire(service)
    gh.publish("0.3.23", b"neutral:late-but-valid")
    entered, release = threading.Event(), threading.Event()

    class EarlyTimeout(threading.Event):
        def wait(self, timeout=None):
            assert entered.wait(2)
            # Windows Event timeout and GetTickCount64 can straddle a tick.
            # Model this deterministically, not by relaxing the deadline or
            # retrying the existing real-clock late-validation regression.
            return False

    def slow_validate(data, version):
        entered.set()
        assert release.wait(5)
        gh.validate(data, version)  # It WILL pass: only the timeout may reject it.

    def assert_timeout():
        if warm:
            result = service.get()
            assert result.stale and result.stale_reason == "feed_timeout"
            assert result.archive is old.archive and result.verified_at == old.verified_at
        else:
            failed(service, "feed_timeout")

    service.validate = slow_validate
    with monkeypatch.context() as patch:
        # Patch module references only: real threading/asyncio clocks keep
        # running, so waits for test cleanup cannot get stuck in a fake clock.
        patch.setattr(feed, "time", SimpleNamespace(monotonic=lambda: 100.))
        patch.setattr(feed, "threading", SimpleNamespace(Event=EarlyTimeout, Thread=threading.Thread))
        try:
            assert_timeout()  # The initiator observes its wait timeout first.
            flight = service.flight
            assert flight is not None and not flight.is_set()
            assert feed.time.monotonic() < service.deadline
            requests = len(gh.calls)
            assert_timeout()  # Must not regress to checking before the next tick.
            assert service.flight is flight and len(gh.calls) == requests
        finally:
            release.set()
            if service.flight is not None:
                flight = service.flight
                assert threading.Event.wait(flight, 2)
        assert service.verified is old  # Late, valid bytes MUST NOT be promoted.
        assert service.error == "feed_timeout" and service.flight is None
        assert service.next_check == 100. + feed._RETRY_SECONDS
        assert_timeout()
        assert len(gh.calls) == requests

    # The timeout belongs to that flight only, not to all later refreshes.
    service.validate = gh.validate
    expire(service)
    recovered = service.get()
    assert not recovered.stale and recovered.version == "0.3.23"
    assert len(gh.calls) == requests + 9  # Re-download: the late bytes were not cached.
