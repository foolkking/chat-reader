"""Single-repository discovery, durable promotion and same-click delivery. No external HTTP."""
import asyncio
import hashlib
import json
import os
import stat
import threading
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import Base
from app.services.artifact_lifecycle import scan_cleanup_candidates
from app.services import extension_release_feed as feed
from app.services.extension_release_store import ReleaseStore
from app.services.extension_template import EXTENSION_ID, validate_neutral_template
from test_auth import auth_client, owner_login  # noqa: F401
from test_extension_distribution import ALIAS, WEB, template
from test_extension_release_feed import GitHub, expire

REFS = "/git/matching-refs/tags/reader-v"
UPDATE = {"X-Reader-Extension-Update": "1"}
SECRET = "synthetic-extension-store-key-0000000000"


class Monorepo(GitHub):
    source = ("foolkking/chat-reader", 1297627534)
    base = "https://api.github.com/repos/" + source[0]
    workflow_path = "/actions/workflows/73005"

    def publish(self, version="0.3.25", archive=None):
        self.archive = archive or template(lambda m: m.update(version=version))
        super().publish(version, self.archive)
        self.routes["/releases/latest"] = {"tag_name": "v99.0.0"}
        self.routes["/releases/tags/" + self.tag] = self.release
        self.refs(self.ref)

    def refs(self, *rows):
        self.routes[REFS] = json.dumps(rows).encode()

    def paths(self):
        return [str(r.url).removeprefix(self.base) for r in self.calls]

    def loaded(self):
        service = self.service(production_validator=True)
        service.load_local()
        return service


def download(service):
    return asyncio.run(service.download())


@pytest.fixture
def publisher(monkeypatch, tmp_path):
    settings = SimpleNamespace(auth_enabled=True, auth_secret_value=lambda: SECRET,
                               offline_storage_dir=str(tmp_path))
    monkeypatch.setattr(feed, "get_settings", lambda: settings)
    return Monorepo()


def test_official_bootstrap_is_the_original_neutral_release_not_a_local_or_private_build(publisher):
    service = publisher.loaded()
    seed = service.local()
    assert seed.stale and seed.version == "0.3.24" and len(seed.archive) == 393510
    assert hashlib.sha256(seed.archive).hexdigest() == "991f953092794ea119973a59754853917a3f8ed5408e8d99ed88f87bd6367b4f"
    validate_neutral_template(seed.archive, seed.version)
    assert not publisher.calls and not service.store.path.exists()
    publisher.refs()
    result = download(service)
    assert result.archive == seed.archive and result.stale_reason == "stable_release_unavailable"
    assert publisher.paths() == [REFS]
    other = GitHub().service()
    other.load_local()
    assert other.verified is None


def test_independent_numeric_channel_skips_missing_draft_and_prerelease_not_the_current_program(publisher):
    gh = publisher
    rows = [dict(gh.ref, ref="refs/tags/reader-v" + v) for v in ("0.3.9", "0.4.7", "0.4.9", "0.4.8", "0.5.0-rc.1")]
    gh.refs(*rows, gh.ref)
    gh.routes["/releases/tags/reader-v0.4.9"] = (404, {}, b"unpublished")
    gh.routes["/releases/tags/reader-v0.4.8"] = dict(gh.release, tag_name="reader-v0.4.8", draft=True)
    gh.routes["/releases/tags/reader-v0.4.7"] = dict(gh.release, tag_name="reader-v0.4.7", prerelease=True)
    result = download(gh.loaded())
    assert result.archive == gh.archive and result.version == "0.3.25" and not result.stale
    assert gh.paths()[:5] == [REFS] + ["/releases/tags/reader-v" + v for v in ("0.4.9", "0.4.8", "0.4.7", "0.3.25")]
    assert "/releases/latest" not in gh.paths() and gh.workflow_path in gh.paths()
    assert gh.run_path in gh.paths() and gh.jobs_path in gh.paths()


def test_every_click_probes_publication_and_unchanged_does_not_download_or_extend_full_proof(publisher):
    gh = publisher
    service = gh.loaded()
    first = download(service)
    deadline = service.next_check
    stamp = service.store.path.stat().st_mtime_ns
    gh.calls.clear()
    assert service.get() is first and not gh.calls
    for _ in range(2):
        assert download(service) is first
    assert gh.paths() == [REFS, "/releases/tags/" + gh.tag] * 2
    assert deadline == service.next_check and stamp == service.store.path.stat().st_mtime_ns
    expire(service)
    assert not download(service).stale
    assert gh.jobs_path in gh.paths() and gh.cdn not in gh.paths()
    assert stamp == service.store.path.stat().st_mtime_ns
    gh.publish("0.4.0")
    upgraded = download(service)
    assert upgraded.version == "0.4.0" and not upgraded.stale and gh.paths().count(gh.cdn) == 1
    assert service.store.read().archive == gh.archive
    assert list(service.store.path.parent.iterdir()) == [service.store.path]


@pytest.mark.parametrize("problem", ["timeout", "repo", "wrong-tag", "wrong-commit", "proof", "run", "job", "sidecar",
                                     "zip", "permissions", "rollback", "same-version", "alias", "duplicate", "disk"])
def test_bad_update_cannot_displace_good_bytes_in_memory_or_on_disk(publisher, problem, monkeypatch):
    gh = publisher
    service = gh.loaded()
    old = download(service)
    before = service.store.path.read_bytes()
    gh.calls.clear()
    gh.publish("0.3.26")
    if problem == "timeout":
        async def fail(_):
            raise TimeoutError
        gh.hook = fail
    elif problem == "repo":
        gh.repo["id"] += 1
    elif problem == "wrong-tag":
        gh.release["tag_name"] = "reader-v0.3.27"
    elif problem == "wrong-commit":
        gh.refs(dict(gh.ref, object={"type": "commit", "sha": "c" * 40}))
    elif problem == "proof":
        gh.release["body"] = ""
    elif problem == "run":
        gh.run["conclusion"] = "failure"
    elif problem == "job":
        gh.release_job["conclusion"] = "skipped"
    elif problem == "sidecar":
        gh.routes["/releases/assets/73004"] = b"invalid"
    elif problem == "zip":
        gh.routes[gh.cdn] = gh.archive[:-1] + b"!"
    elif problem == "permissions":
        gh.publish("0.3.26", template(lambda m: m.update(version="0.3.26", permissions=["tabs"])))
    elif problem == "rollback":
        gh.publish("0.3.24")
    elif problem == "same-version":
        gh.publish(old.version, template(extra="different.js"))
    elif problem == "alias":
        gh.publish(old.version + ".0")
    elif problem == "duplicate":
        gh.refs(gh.ref, gh.ref)
    elif problem == "disk":
        def deny(src, dest):
            raise OSError("simulated disk rejection")
        monkeypatch.setattr(feed.os, "replace", deny)
    result = download(service)
    assert result.stale and result.stale_reason and result.archive is old.archive and service.verified is old
    assert service.store.path.read_bytes() == before and list(service.store.path.parent.iterdir()) == [service.store.path]
    assert gh.loaded().local().archive == old.archive


def test_offline_restart_and_recovery_without_waiting_passive_ttl(publisher):
    gh = publisher
    old = download(gh.loaded())
    service = gh.loaded()
    gh.routes[REFS] = (503, {}, b"outage")
    cached = download(service)
    assert cached.stale and cached.archive == old.archive and cached.sha256 == old.sha256
    gh.publish("0.10.0")
    assert download(service).version == "0.10.0"
    assert not service.local().stale


@pytest.mark.parametrize("status", [403, 429])
def test_rate_limited_click_does_not_hammer_github(publisher, status):
    gh = publisher
    service = gh.loaded()
    gh.routes[REFS] = (status, {}, b"rate limit")
    assert download(service).stale and download(service).stale and gh.paths() == [REFS]
    service.limited_until = 0
    gh.publish()
    assert not download(service).stale


def test_cache_authentication_rejects_key_rotation_source_substitution_and_changed_bytes(publisher, tmp_path):
    gh = publisher
    service = gh.loaded()
    latest = download(service)
    path = service.store.path
    assert service.store.read().identity() == latest.identity()
    assert ReleaseStore(tmp_path, gh.source, SECRET + "changed").read() is None
    other = ReleaseStore(tmp_path, GitHub.source, SECRET)
    other.path.write_bytes(path.read_bytes())
    assert other.read() is None
    original = path.read_bytes()
    for bad in (original[:-1], original.replace(b"0.3.25", b"9.9.99", 1), b"x" * (feed.MAX_ZIP + 1025)):
        path.write_bytes(bad)
        assert service.store.read() is None and gh.loaded().local().version == "0.3.24"


def test_concurrent_downloaders_share_single_promotion_and_cancellation_is_local(publisher):
    gh = publisher
    service = gh.loaded()
    entered, release = threading.Event(), threading.Event()

    async def pause(path):
        if path == gh.cdn:
            entered.set()
            while not release.is_set():
                await asyncio.sleep(.005)

    gh.hook = pause

    async def run():
        tasks = [asyncio.create_task(service.download()) for _ in range(40)]
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            assert not any(t.done() for t in tasks)
            tasks[0].cancel()
            with pytest.raises(asyncio.CancelledError):
                await tasks[0]
            assert not service.store.path.exists()
        finally:
            release.set()
        return await asyncio.gather(*tasks[1:])

    results = asyncio.run(run())
    assert all(r is service.verified and not r.stale and r.archive == gh.archive for r in results)
    assert gh.paths().count(REFS) == gh.paths().count(gh.cdn) == 1
    assert service.store.read().archive == gh.archive


def test_expired_staging_cannot_replace_or_leak_a_file(publisher, monkeypatch):
    service = publisher.loaded()
    old = download(service)
    publisher.publish("0.3.26")
    stage = service.store.stage

    @contextmanager
    def late(candidate):
        with stage(candidate) as tmp:
            with service.lock:
                service.flight_timed_out = True
            yield tmp

    monkeypatch.setattr(service.store, "stage", late)
    assert download(service).stale_reason == "feed_timeout"
    assert service.store.read().identity() == old.identity()
    assert list(service.store.path.parent.iterdir()) == [service.store.path]


def test_authenticated_same_click_promotion_origin_pin_and_legacy_409(publisher, auth_client, monkeypatch):
    gh = publisher
    service = gh.loaded()
    monkeypatch.setattr(feed, "_default_feed", service)
    monkeypatch.setenv("PUBLIC_WEB_ORIGIN_ALIASES", ALIAS)
    monkeypatch.setenv("READER_EXTENSION_IDS", EXTENSION_ID)
    get_settings.cache_clear()
    headers = {**UPDATE, "Origin": ALIAS}
    status, package = WEB + "status", WEB + "template"
    pin = {"version": "0.3.24", "sha256": feed._SEED_SHA256}
    assert auth_client.post(package, headers=headers, json=pin).status_code == 401
    assert owner_login(auth_client).status_code == 200
    assert auth_client.post(package, headers={**headers, "Origin": "https://unregistered.example.test"}, json=pin).status_code == 403
    response = auth_client.post(status, headers=headers)
    assert response.json()["version"] == pin["version"] and response.headers["X-Reader-Extension-Status"] == "local"
    assert not gh.calls
    result = auth_client.post(package, headers=headers, json=pin)
    assert result.status_code == 200 and result.content == gh.archive and service.store.read().archive == result.content
    assert result.headers["X-Reader-Install-Origin"] == ALIAS and "no-store" in result.headers["cache-control"]
    assert result.headers["X-Reader-Extension-Version"] == "0.3.25" and result.headers["X-Reader-Extension-Stale"] == "0"
    assert result.headers["X-Reader-Extension-SHA256"] == hashlib.sha256(gh.archive).hexdigest()
    assert auth_client.post(package, headers={"Origin": ALIAS}, json=pin).status_code == 409
    assert gh.paths().count(REFS) == 2  # new and legacy clients both check on click
    for version in ("0.3.25", "0.3.25.0", "0.3.26", "01.0"):
        assert auth_client.post(package, headers=headers, json={**pin, "version": version}).status_code == 409
    gh.routes[REFS] = (503, {}, b"outage")
    stale = auth_client.post(package, headers=headers, json=pin)
    assert stale.status_code == 200 and stale.content == result.content and stale.headers["X-Reader-Extension-Stale"] == "1"
    assert all("cookie" not in r.headers and "authorization" not in r.headers and "origin" not in r.headers for r in gh.calls)


def test_site_cache_is_bounded_and_never_a_disposable_user_artifact(publisher):
    service = publisher.loaded()
    result = download(service)
    path = service.store.path
    assert path.is_file() and not path.is_symlink() and not path.parent.is_symlink()
    if os.name == "posix":
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    size = path.stat().st_size
    assert len(result.archive) < size <= len(result.archive) + 1024
    engine = create_engine("sqlite:///:memory:")
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            scan = scan_cleanup_candidates(db, roots={"offline": path.parent.parent}, grace_seconds=0)
        assert scan.complete and not scan.candidates
        assert scan.summary["UNSAFE_PROTECTED"] == {"candidate_count": 1, "candidate_bytes": size}
    finally:
        engine.dispose()


def test_overlapping_container_cannot_replace_newer_disk_snapshot(publisher):
    gh = publisher
    slow, fast = gh.loaded(), gh.loaded()
    gh.publish("0.4.0")
    high = download(fast)
    gh.publish("0.3.26")
    assert download(slow).stale_reason == "version_rollback"
    assert slow.store.read().identity() == high.identity()
    assert gh.loaded().local().archive == high.archive


def test_new_tag_during_passive_refresh_joins_without_serving_the_old_snapshot(publisher):
    gh = publisher
    service = gh.loaded()
    old = download(service)
    gh.publish("0.3.26")
    gh.calls.clear()
    expire(service)
    entered, resume = threading.Event(), threading.Event()

    async def pause(path):
        if path == gh.cdn:
            entered.set()
            while not resume.is_set():
                await asyncio.sleep(.005)

    gh.hook = pause

    async def run():
        leader = asyncio.create_task(asyncio.to_thread(service.get))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            follower = asyncio.create_task(service.download())
            await asyncio.sleep(0)
            assert not follower.done() and service.local().archive == old.archive
        finally:
            resume.set()
        return await asyncio.gather(leader, follower)

    passive, clicked = asyncio.run(run())
    assert clicked is passive and clicked.version == "0.3.26" and not clicked.stale
    assert gh.paths().count(REFS) == gh.paths().count(gh.cdn) == 1


def test_no_cached_copy_and_no_bootstrap_return_an_explicit_unavailable_response(publisher, monkeypatch):
    monkeypatch.setattr(feed, "_SEED_SHA256", "0" * 64)
    service = publisher.loaded()
    assert service.verified is None
    publisher.refs()
    with pytest.raises(feed.ReleaseFeedError, match="stable_release_unavailable"):
        download(service)
    assert not service.store.path.exists()


def test_annotated_tag_must_peel_to_the_successful_run_and_not_a_program_ref(publisher):
    gh = publisher
    gh.refs(dict(gh.ref, object={"type": "tag", "sha": "b" * 40}))
    gh.routes["/git/tags/" + "b" * 40] = {"sha": "b" * 40, "object": gh.ref["object"]}
    service = gh.loaded()
    assert download(service).archive == gh.archive
    gh.routes["/git/tags/" + "b" * 40]["object"] = {"type": "commit", "sha": "c" * 40}
    assert download(service).stale and gh.paths().count(gh.cdn) == 1
