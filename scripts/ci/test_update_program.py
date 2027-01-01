import gzip
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tarfile
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import program_proof as proof
import program_fixture_paths

ROOT = Path(__file__).resolve().parents[2]


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


stream = load("stream", "deploy/backup_stream.py")
host = load("adapter", "deploy/updater/host.py")
restore = load("isolated_restore", "deploy/updater/prove_recovery.py")


class ProgramScratch(unittest.TestCase):
    def test_scratch_exists_before_certificate_and_is_reused_by_enrollment(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scratch = program_fixture_paths.ensure_program_scratch(root)
            self.assertEqual(scratch, root / "program-scratch")
            self.assertTrue(scratch.is_dir())
            if os.name == "posix":
                self.assertEqual(scratch.stat().st_mode & 0o777, 0o700)

            round_file = scratch / "round.json"
            round_file.write_text('{"synthetic":true}', encoding="utf8")
            self.assertEqual(program_fixture_paths.ensure_program_scratch(root), scratch)
            self.assertEqual(round_file.read_text(encoding="utf8"), '{"synthetic":true}')

    def test_enrollment_round_is_created_once_from_current_container_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            identities = {"api": "container-a", "web": "container-b"}
            round_file = program_fixture_paths.ensure_program_round(root, identities)
            self.assertEqual(round_file, root / "program-scratch" / "round.json")
            self.assertEqual(json.loads(round_file.read_bytes()), identities)
            if os.name == "posix":
                self.assertEqual(round_file.stat().st_mode & 0o777, 0o600)
            self.assertEqual(program_fixture_paths.ensure_program_round(root, identities), round_file)

    def test_enrollment_round_refuses_stale_identity_without_overwriting(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            identities = {"api": "container-a", "web": "container-b"}
            round_file = program_fixture_paths.ensure_program_round(root, identities)
            with self.assertRaises(ValueError):
                program_fixture_paths.ensure_program_round(root, {"api": "container-x", "web": "container-b"})
            self.assertEqual(json.loads(round_file.read_bytes()), identities)

    def test_enrollment_round_refuses_a_directory_collision(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scratch = program_fixture_paths.ensure_program_scratch(root)
            (scratch / "round.json").mkdir()
            with self.assertRaises(ValueError):
                program_fixture_paths.ensure_program_round(root, {"api": "container-a"})

    def test_scratch_refuses_a_non_directory_collision(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "program-scratch").write_text("not a directory", encoding="utf8")
            with self.assertRaises(ValueError):
                program_fixture_paths.ensure_program_scratch(root)


class Bundle(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.body = {
            "format": 1,
            "version": "v1.1.0",
            "revision": "b" * 40,
            "repository": "demo/source",
            "repository_id": 5,
            "archive_sha256": "b" * 64,
            "images": {r: {"config": "sha256:" + "b" * 64} for r in proof.PARTS},
        }
        self.p = {k: v for k, v in self.body.items() if k != "images"}
        self.p.update(
            release_run=123,
            release_attempt=2,
            verification_key_sha256=proof.digest(b"x" * 32),
            mode="program",
            from_version="v1.0.0",
            from_revision="a" * 40,
            from_archive_sha256="a" * 64,
            roles=["api"],
            checks=proof.TESTS,
            from_config={r: "sha256:" + "a" * 64 for r in proof.PARTS},
            target_config={r: i["config"] for r, i in self.body["images"].items()},
        )

    def signed_input(self, p):
        path = self.root / "kit.tar.gz"
        member = tarfile.TarInfo("deploy/updater/program-evidence.json")
        b = proof.packed(p)
        member.size = len(b)
        with tarfile.open(path, "w:gz") as t:
            t.addfile(member, io.BytesIO(b))
        return proof.for_signer(path, self.body, proof.packed(self.body), 123, 2, b"x" * 32)

    def test_detached_receipt_covers_exact_rehearsal_and_manifest(self):
        raw, pair = self.signed_input(self.p)
        data = json.loads(pair)
        self.assertEqual(data["evidence_sha256"], proof.digest(raw))
        self.assertEqual(data["target_manifest_sha256"], proof.digest(proof.packed(self.body)))
        self.assertEqual(data["from_config"], self.p["from_config"])

    def test_unproven_version_has_no_signed_fast_path(self):
        for reason in ("unproven_changes", "runtime_drift"):
            _, pair = self.signed_input(dict(self.p, mode="full", reason=reason))
            self.assertIsNone(pair)
        for change in (
            {"checks": []},
            {"roles": ["import-worker"]},
            {"repository_id": 6},
            {"revision": "a" * 40},
            {"target_config": {}},
            {"release_run": 124},
            {"release_attempt": 1},
            {"verification_key_sha256": "0" * 64},
            {"from_revision": "b" * 40},
            {"from_version": "v1.2.0"},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.signed_input(dict(self.p, **change))

    def test_only_reviewed_pure_changes(self):
        s = (ROOT / proof.API).read_text(encoding="utf8")
        self.assertTrue(proof.pure(s, s.replace("match_start - 80", "match_start - 72", 1)))
        self.assertFalse(proof.pure(s, s.replace("match_start - 80", "open(text)", 1)))
        self.assertFalse(
            proof.pure(
                s,
                s.replace(
                    "normalized_query = query.strip()", "db.commit()\n    normalized_query = query.strip()", 1
                ),
            )
        )
        self.assertTrue(proof.css("  gap: 3px;", "  gap: 4px;"))
        self.assertFalse(proof.css("  color: red;", "  color: url(elsewhere);"))
        self.assertFalse(proof.css(".first {", ".different {"))


class Backup(unittest.TestCase):
    def test_failed_producer_or_writer_cannot_publish_a_partial_backup(self):
        env = dict(
            os.environ, SCRIPT_DIR=(ROOT / "deploy").as_posix(), PYTHON=Path(sys.executable).as_posix()
        )
        for failure in ("producer", "writer", "none"):
            w = self.d / failure
            w.mkdir()
            cmd = (
                "partial() { printf bytes; " + ("return 7" if failure == "producer" else "return 0") + "; };"
            )
            if failure == "writer":
                (w / "postgres.dump").write_bytes(b"do not replace")
            r = subprocess.run(
                [
                    "sh",
                    "-c",
                    '. "$SCRIPT_DIR/backup_volume_reader.sh";'
                    + cmd
                    + "if backup_stream_to postgres.dump partial; then exit 0; else exit 1; fi",
                ],
                env=dict(env, work_dir=w.as_posix()),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self.assertEqual(r.returncode == 0, failure == "none")
            if failure == "writer":
                self.assertEqual((w / "postgres.dump").read_bytes(), b"do not replace")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)
        b = io.BytesIO()
        with tarfile.open(fileobj=b, mode="w:gz") as t:
            m = tarfile.TarInfo("file")
            m.size = 4
            t.addfile(m, io.BytesIO(b"data"))
        self.archive = b.getvalue()
        for name in stream.PARTS:
            stream.write(
                self.d / name, io.BytesIO(self.archive if name.endswith(".gz") else b"synthetic pg component")
            )
        self.resign()

    def resign(self):
        sums = [hashlib.sha256((self.d / n).read_bytes()).hexdigest() + "  " + n for n in stream.PARTS]
        text = "\n".join(sums) + "\n"
        (self.d / "SHA256SUMS").write_text(text)
        (self.d / "MANIFEST").write_text(
            "schema_version=1\ncreated_at=20261121T102354Z\nsource_sha=fixture\npostgres_tool=pg_dump\nsource=postgres-and-business-volumes\ncomponents=postgres,imports,exports,offline,assets\n"
            + text
        )

    def test_independent_read_detects_changed_disk_bytes(self):
        (self.d / "postgres.dump").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            stream.check_files(self.d)

    def test_incomplete_components_and_manifest_rejected_before_streaming(self):
        (self.d / "SHA256SUMS").write_text((self.d / "SHA256SUMS").read_text().splitlines()[0] + "\n")
        with self.assertRaises(ValueError):
            stream.check_files(self.d)
        self.resign()
        (self.d / "MANIFEST").write_text(
            (self.d / "MANIFEST").read_text().replace("schema_version=1", "schema_version=2")
        )
        with self.assertRaises(ValueError):
            stream.check_files(self.d)

    def test_valid_and_damaged_tar_even_when_checksum_matches(self):
        # Same host Linux tools as shipping. Windows uses its MSYS equivalents
        # when invoked locally, CI always runs this full path under GNU/Linux.
        stream.check_files(self.d)
        for bad in (self.archive[:-6], gzip.compress(b"not a tar archive\n")):
            (self.d / "assets.tar.gz").write_bytes(bad)
            self.resign()
            with self.assertRaises((ValueError, BrokenPipeError)):
                stream.check_files(self.d)

    def test_isolated_restore_never_follows_links_or_parent_paths(self):
        for member in ("../outside", "/outside", "link"):
            p = self.d / "bad.tgz"
            with tarfile.open(p, "w:gz") as t:
                m = tarfile.TarInfo(member)
                if member == "link":
                    m.type = tarfile.SYMTYPE
                    m.linkname = "outside"
                t.addfile(m)
            with self.assertRaises(ValueError):
                restore.restore_files(p, self.d)


class ProtectedHost(unittest.TestCase):
    def test_writable_code_loader_or_changed_workdir_is_not_stock(self):
        normal = {"Env": ["PATH=/usr/bin", "PYTHONUNBUFFERED=1"], "WorkingDir": "/app"}
        self.assertTrue(
            host.Host.stock_runtime(dict(normal, Env=normal["Env"] + ["AUTH_ENABLED=true"]), normal)
        )
        for changed in (
            dict(normal, WorkingDir="/tmp"),
            dict(normal, Env=normal["Env"] + ["PYTHONPATH=/data/assets"]),
        ):
            self.assertFalse(host.Host.stock_runtime(changed, normal))

    def test_program_profile_never_replaces_a_writable_or_privileged_core(self):
        node = {
            "Id": "a" * 64,
            "HostConfig": {
                "ReadonlyRootfs": True,
                "Privileged": False,
                "CapDrop": ["ALL"],
                "SecurityOpt": ["no-new-privileges:true"],
            },
            "Config": {"Labels": {"com.docker.compose.service": "api"}},
            "Mounts": [
                {
                    "Destination": "/tmp",
                    "Type": "bind",
                    "Source": str(host.SCRATCH / "api"),
                    "RW": True,
                    "Propagation": "rprivate",
                }
            ],
        }
        adapter = object.__new__(host.Host)
        with patch.object(host, "PROFILE", Path(__file__)), patch.object(adapter, "scratch_safe"):
            adapter.check_core(node)
            for edits in (
                {"ReadonlyRootfs": False},
                {"Tmpfs": {"/app": "rw"}},
                {"Devices": [{}]},
                {"CapAdd": ["SYS_ADMIN"]},
            ):
                with self.subTest(edits=edits), self.assertRaises(ValueError):
                    adapter.check_core(dict(node, HostConfig=dict(node["HostConfig"], **edits)))
            with self.assertRaises(ValueError):
                adapter.check_core(dict(node, Mounts=[{"Destination": "/usr"}]))


class ProgramImageAdmission(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.docker = self.root / "docker"
        self.docker.mkdir()
        self.h = h = object.__new__(host.Host)
        h.dir = self.root / "job"
        h.dir.mkdir()
        h.immutables = {}
        self.archive = h.dir / "chat-reader-images.tar.gz"
        self.plan = {"mode": "program", "roles": ["web"]}
        (h.dir / "plan.json").write_text(json.dumps(self.plan))
        self.enterContext(patch.object(host, "PROFILE", h.dir / "plan.json"))
        self.enterContext(patch.object(host, "docker_read", self.read_docker))
        # The fixture disk holds only small tar files. Exercise the host's
        # capacity checks independently with exact per-mount free byte counts.
        self.enterContext(patch.object(host.shutil, "disk_usage", return_value=SimpleNamespace(free=1 << 30)))
        self.commands = []
        h.run = self.command
        self.cached = {}
        self.make_archive()

    @staticmethod
    def tar(entries):
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w") as archive:
            for name, data in entries.items():
                info = tarfile.TarInfo(name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        return out.getvalue()

    def make_archive(self, *, different_parent=False, fault="", big=False):
        # Legacy Docker save and nested gzip layers. The configs bind the
        # uncompressed layer bytes, irrespective of their transport encoding.
        h = self.h
        revision = "b" * 40
        h.new = {"revision": revision, "images": {}, "transition": self.plan,
                 "repository": "fixture/reader", "schema": "same"}
        top = self.tar({"top": b"x" * ((3 << 20) if big else 23781)})
        root = self.tar({"base": b"common"})
        raw = {"api": root, "web": self.tar({"base": b"second"}) if different_parent else root}
        self.base, self.top = len(root), len(top)
        files = {}
        manifest = []
        for role in ("api", "web"):
            layers = [raw[role], top]
            digests = ["sha256:" + host.sha(b) for b in layers]
            labels = {"org.opencontainers.image.revision": revision,
                      "org.opencontainers.image.source": "https://github.com/fixture/reader"}
            cfg = json.dumps({"config": {"Labels": labels, "Env": ["ROLE=" + role]},
                              "os": "linux", "architecture": "amd64",
                              "rootfs": {"type": "layers", "diff_ids": digests}}).encode()
            key = host.sha(cfg)
            files[key + ".json"] = cfg
            h.new["images"][role] = {"config": "sha256:" + key, "rootfs": digests, "engine_ids": ["sha256:" + key]}
            tags = ["web"] if role == "web" else ["api", "import-worker", "migrate"]
            paths = []
            for n, data in enumerate(layers):
                name = role + str(n) + "/layer.tar"
                if role == "web" and fault == ("compressed" if n else "plain"):
                    data = data[:-1] + b"!"
                payload = gzip.compress(data, mtime=0) if n else data
                if role == "web" and n and fault == "truncated":
                    payload = payload[:-4]
                files[name] = payload
                paths.append(name)
            manifest.append({"RepoTags": [f"chat-reader-{tag}:{revision}" for tag in tags],
                             "Config": key + ".json", "Layers": paths})
        files["manifest.json"] = json.dumps(manifest).encode()
        raw = self.tar(files)
        self.expanded = len(raw)
        self.archive.write_bytes(gzip.compress(raw, mtime=0))
        h.new["archive_bytes"] = self.archive.stat().st_size
        h.old = dict(h.new, revision="a" * 40)
        self.cache(h.old)

    def cache(self, release):
        for tag in (*host.ROLES, "migrate"):
            role = "web" if tag == "web" else "api"
            image = release["images"][role]
            rev = release["revision"]
            record = {"Id": image["config"], "RootFS": {"Layers": image["rootfs"]},
                      "Os": "linux", "Architecture": "amd64", "Config": {"Labels": {
                          "org.opencontainers.image.source": "https://github.com/fixture/reader",
                          "org.opencontainers.image.revision": rev}}}
            self.cached[f"chat-reader-{tag}:{rev}"] = self.cached[record["Id"]] = record

    def read_docker(self, path):
        if path == "info":
            return {"DockerRootDir": str(self.docker)}
        self.assertTrue(path.startswith("images/") and path.endswith("/json"))
        ref = path[7:-5].replace("%3A", ":")
        if ref not in self.cached:
            raise host.ImageAbsent()
        return self.cached[ref]

    def command(self, args, **kwargs):
        self.commands.append(args[:2])
        if args[:2] == ["docker", "load"]:
            self.cache(self.h.new)
        else:
            self.assertEqual(args[:2], ["docker", "run"])
            return "same (head)"

    def test_charge_only_verified_chains_including_distinct_parents(self):
        for different in (False, True):
            self.make_archive(different_parent=different, big=True)
            layers = self.h.new["images"]["api"]["rootfs"]
            distinct = (self.base + self.top) if different else 0
            for held, missing in (([], self.base + self.top), ([layers[:1]], self.top), ([layers], 0)):
                with self.subTest(different=different, missing=missing):
                    self.assertEqual(host.archive_admission(self.archive, self.h.new, True, held),
                                     self.expanded + missing + distinct)

    def test_oci_name_and_unpacked_digest_cover_different_bytes(self):
        layer = self.tar({"top": bytes(range(255)) * 16000})
        for data in (layer, gzip.compress(layer, mtime=0)):
            with self.subTest(compressed=data != layer):
                name = "blobs/sha256/" + host.sha(data)
                member = SimpleNamespace(size=len(data))
                size, digest, _ = host.measure_blob(io.BytesIO(data), member, name, len(layer))
                self.assertEqual((size, digest), (len(layer), "sha256:" + host.sha(layer)))
                with self.assertRaises(ValueError):
                    host.measure_blob(io.BytesIO(data), member, "blobs/sha256/" + "0" * 64, len(layer))
                with self.assertRaises(ValueError):
                    host.measure_blob(io.BytesIO(data), member, name, len(layer) - 1)

    def test_damaged_layer_rejected_even_when_claimed_as_cached(self):
        for fault in ("plain", "compressed", "truncated"):
            with self.subTest(fault=fault):
                self.commands.clear()
                self.make_archive(fault=fault, big=True)
                with self.assertRaises(ValueError) as refused:
                    self.h.do("stage")
                self.assertNotIsInstance(refused.exception, host.InsufficientSpace)
                self.assertFalse(self.commands)

    def test_program_public_timeout_identifies_an_unreachable_site_only(self):
        h = self.h
        h.live = lambda target: None
        h.probe = lambda *args: False
        with self.assertRaises(host.PublicProbeFailed):
            h.do("classify-program")
        with patch.object(host.time, "monotonic", side_effect=[0, 61]), self.assertRaises(host.PublicProbeFailed):
            h.program_ready(h.new, ["web"])
        with self.assertRaises(ValueError) as invalid:
            h.program_ready(dict(h.new, revision="invalid"), ["web"])
        self.assertNotIsInstance(invalid.exception, host.PublicProbeFailed)

    def test_candidate_cache_credits_only_the_installed_prefix(self):
        h = self.h
        budget = []
        h.program_budget = budget.append
        for cached in ("none", "web", "all"):
            with self.subTest(cached=cached):
                self.make_archive(different_parent=True)
                self.cached.clear()
                h.immutables.clear()
                h.old["images"] = {}
                for role, image in h.new["images"].items():
                    key = "sha256:" + host.sha(role.encode())
                    h.old["images"][role] = dict(image, config=key, engine_ids=[key], rootfs=image["rootfs"][:1])
                self.cache(h.old)
                if cached != "none":
                    self.cache(h.new)
                    if cached == "web":
                        for tag in ("api", "migrate", "import-worker"):
                            self.cached.pop("chat-reader-" + tag + ":" + h.new["revision"])
                h.do("stage")
                expected = {"none": 2, "web": 1, "all": 0}[cached]
                self.assertEqual(budget[-1], self.expanded + expected * self.top)

    def test_budget_at_each_boundary_before_and_after_download(self):
        # Simulate mount identity separately from reported free bytes.
        real_stat = Path.stat
        h = self.h
        for split in (True, False):
            def stat(path, *args, **kwargs):
                result = real_stat(path, *args, **kwargs)
                if path == self.docker and split:
                    return os.stat_result((result.st_mode, result.st_ino, result.st_dev + 1, *result[3:]))
                return result

            for op in ("space", "stage", "switch"):
                journal = (128 << 20) + (h.new["archive_bytes"] if op == "space" else 0)
                engine = (512 << 20) + (self.expanded if op == "stage" else 0)
                demand = {h.dir: journal, self.docker: engine} if split else {h.dir: journal + engine}
                for low in [*demand, None]:
                    with self.subTest(split=split, op=op, low=low):
                        self.commands.clear()

                        def usage(path):
                            mount = Path(path) if split else h.dir
                            return SimpleNamespace(free=demand[mount] - int(mount == low))

                        def perform():
                            h.program_budget() if op == "switch" else h.do(op)

                        with patch.object(Path, "stat", stat), patch.object(host.shutil, "disk_usage", usage):
                            if low:
                                with self.assertRaises(host.InsufficientSpace):
                                    perform()
                            else:
                                perform()
                        self.assertEqual(self.commands, [["docker", "load"], ["docker", "run"]]
                                         if not low and op == "stage" else [])

    def test_same_tag_must_match_before_and_after_loading(self):
        h = self.h
        self.cache(h.new)
        tag = "chat-reader-migrate:" + h.new["revision"]
        self.cached[tag] = dict(self.cached[tag], Id="unexpected")
        with self.assertRaises(ValueError) as refused:
            h.do("stage")
        self.assertNotIsInstance(refused.exception, host.InsufficientSpace)
        self.assertFalse(self.commands)
        self.cache(h.new)
        h.immutables.clear()

        def substitute(args, **kwargs):
            self.command(args, **kwargs)
            if args[:2] == ["docker", "load"]:
                self.cached[tag] = dict(self.cached[tag], Id="unexpected")

        h.run = substitute
        with self.assertRaises(ValueError):
            h.do("stage")
        self.assertEqual(self.commands, [["docker", "load"]])


class DurableReceipts(unittest.TestCase):
    def test_failed_writes_preserve_the_original_and_retire_only_the_private_file(self):
        for step in ("write", "short", "sync", "replace", "foreign"):
            with self.subTest(step=step), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                path = root / "current-images.env"
                path.write_bytes(b"original")
                foreign = []
                failure = OSError("interrupted " + step)
                create = tempfile.NamedTemporaryFile

                def opening(*args, **kwargs):
                    file = create(*args, **kwargs)
                    if step in ("write", "short"):
                        def write(data):
                            if step == "write":
                                raise failure
                            return 1

                        file.write = write
                    return file

                def replace(source, destination):
                    if step == "foreign":
                        name = Path(source)
                        name.rename(root / "other")
                        name.write_bytes(b"unrelated")
                        foreign.append(name)
                    raise failure

                with patch.object(tempfile, "NamedTemporaryFile", opening), patch.object(os, "replace", replace), \
                        patch.object(os, "fsync", side_effect=failure if step == "sync" else os.fsync), \
                        self.assertRaises(OSError) as caught:
                    host.durable(path, b"replacement")
                if step == "short":
                    self.assertIsNot(caught.exception, failure)
                else:
                    self.assertIs(caught.exception, failure)
                self.assertEqual(path.read_bytes(), b"original")
                if step == "foreign":
                    self.assertEqual(foreign[0].read_bytes(), b"unrelated")
                    self.assertEqual((root / "other").read_bytes(), b"replacement")
                else:
                    self.assertEqual(list(root.iterdir()), [path])


class InterruptedProgramRestore(unittest.TestCase):
    """Exercise the host protocol on disk, substituting only the host and Docker observations."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        jobs = root / "jobs"
        profile = root / "profile"
        profile.write_text("enabled")
        for name, value in (("JOBS", jobs), ("GATE", root / "gate"), ("PROFILE", profile)):
            self.enterContext(patch.object(host, name, value))
        self.roles = ["api", "web"]
        self.plan = {"mode": "program", "roles": self.roles}
        stage = "a" * 32
        source = jobs / stage
        source.mkdir(parents=True)
        (source / "plan.json").write_text(json.dumps(self.plan))
        self.adapter = a = object.__new__(host.Host)
        a.dir = jobs / ("b" * 32)
        a.dir.mkdir()
        a.refs = {}
        (a.dir / "staging-job").write_text(stage)
        (a.dir / "program.json").write_text(json.dumps({"Plan": self.plan, "Stage": stage, "Rollback": False}))
        self.marker = a.dir / "program-mutating"
        self.marker.write_text("1")

        def release(revision):
            return {"schema": "same", "provider_abi": "same", "job_abi": "same", "revision": revision * 40,
                    "images": {"api": {}, "web": {}}}

        a.old, a.new, a.fp = release("a"), release("b"), "unchanged"
        a.fingerprint = lambda: a.fp
        a.file_seal = lambda: "config"
        a.schema = lambda: "same"
        a.protected = lambda: {"api": ["assets"], "postgres": ["business-data"]}
        a.pointer_matches = lambda release: self.assertIs(release, a.old)
        a.ctr = lambda role: role
        a.image = lambda role, release: role + "-" + release["revision"]
        self.nodes = {role: {
            "Id": role, "Image": a.image(role, a.old), "RestartCount": 0,
            "State": {"StartedAt": "before", "Running": True, "Restarting": False,
                      "OOMKilled": False, "Health": {"Status": "healthy"}},
        } for role in host.ROLES + ("postgres",)}
        self.baseline = {
            "live": {"schema": "same", "config": "config", "roles": [
                [role, node["Image"], "before", 0] for role, node in self.nodes.items()
            ]}, "mounts": a.protected(),
        }
        (source / "incumbent").write_text(json.dumps(self.baseline["live"]))
        self.receipt = a.dir / "program-baseline"
        self.receipt.write_text(json.dumps(self.baseline))
        a.inspect = lambda kind, role: self.nodes[role]
        self.checked, self.calls = [], []

        def live(release, running, roles):
            for role in roles:
                self.checked.append(role)
                host.need(a.image(role, release) == self.nodes[role]["Image"])

        a.live = live
        a.run = lambda cmd, **kwargs: self.calls.append(("stop", cmd[4:]))
        a.dc = lambda *args, **kwargs: self.calls.append(("up", list(args[6:])))

        def ready(target, roles):
            self.calls.append(("verify", list(roles)))
            return self.baseline["live"]

        a.program_ready = ready

    def test_space_lost_during_preflight_refuses_before_the_first_stop(self):
        a = self.adapter
        self.marker.unlink()
        self.receipt.unlink()
        a.new["installed_roles"] = {"import-worker": {"revision": a.old["revision"], "image": a.old["images"]["api"]}}
        a.exclusive = lambda: None
        a.running_receipt = lambda target, roles: self.baseline["live"]
        disk = SimpleNamespace(free=640 << 20)

        def ready(target, roles):
            disk.free -= 1
            return self.baseline["live"]

        a.program_ready = ready
        with patch.object(host, "docker_read", return_value={"DockerRootDir": str(a.dir.parent)}), \
                patch.object(host.shutil, "disk_usage", return_value=disk), \
                patch.object(host, "durable", side_effect=lambda path, data: path.write_bytes(data.encode())) as write:
            a.do("program-preflight")
            write.reset_mock()
            with self.assertRaises(host.InsufficientSpace):
                a.do("program-switch")
            write.assert_not_called()
        self.assertFalse(self.marker.exists())
        self.assertFalse(self.calls)

    def test_restore_reports_unchanged_only_for_the_exact_live_baseline(self):
        a = self.adapter
        for started in (False, True):
            with self.subTest(started=started):
                if started:
                    self.marker.write_text("1")
                else:
                    self.marker.unlink()
                with patch.object(a, "program_ready", return_value=self.baseline["live"]) as ready:
                    self.assertEqual(a.do("program-restore"), "unchanged")
                ready.assert_called_once_with(a.old, self.roles)
                self.assertFalse(self.calls)

    def test_unmarked_drift_or_incomplete_verification_never_reports_restoration(self):
        a = self.adapter
        self.marker.unlink()
        for change in ("stopped", "switched", "restart", "missing-receipt", "probe-failed"):
            with self.subTest(change=change):
                node = self.nodes["web"]
                node["State"]["Running"] = change != "stopped"
                node["Image"] = a.image("web", a.new if change == "switched" else a.old)
                live = json.loads(json.dumps(self.baseline["live"]))
                if change == "restart":
                    live["roles"][host.ROLES.index("web")][3] += 1
                with patch.object(a, "program_ready", return_value=None if change == "missing-receipt" else live,
                                  side_effect=ValueError if change == "probe-failed" else None), \
                        self.assertRaises(ValueError):
                    a.do("program-restore")
                self.assertFalse(self.calls)

    def test_verified_recovery_distinguishes_a_previous_restart_from_no_change(self):
        a = self.adapter
        live = json.loads(json.dumps(self.baseline["live"]))
        live["roles"][0][2] = "recreated"
        with patch.object(a, "program_ready", return_value=live):
            self.assertEqual(a.do("program-restore"), "restored")
        self.assertFalse(self.calls)
        self.nodes["web"]["State"]["Running"] = False
        self.assertEqual(a.do("program-restore"), "restored")
        self.assertEqual(self.calls, [("stop", ["web"]), ("up", ["web"]), ("verify", self.roles)])

    def test_restore_rechecks_unselected_roles_and_configuration_after_health(self):
        a = self.adapter
        for change in ("worker", "postgres", "config", "schema", "fingerprint", "mounts"):
            with self.subTest(change=change):
                current = json.loads(json.dumps(self.baseline["live"]))
                current["roles"][0][2] = "recreated"
                if change in ("worker", "postgres"):
                    current["roles"][1 if change == "worker" else -1][3] += 1
                if change in ("config", "schema"):
                    current[change] = "drift"
                mounts = self.baseline["mounts"]
                with patch.object(a, "program_ready", return_value=current), \
                        patch.object(a, "fingerprint", side_effect=[a.fp, "drift" if change == "fingerprint" else a.fp]), \
                        patch.object(a, "protected", side_effect=[mounts, {} if change == "mounts" else mounts]), \
                        self.assertRaises(ValueError):
                    a.do("program-restore")
                self.assertFalse(self.calls)

    def test_ambiguous_marker_is_not_absence(self):
        a = self.adapter
        with patch.object(Path, "lstat", side_effect=PermissionError), self.assertRaises(PermissionError):
            a.do("program-restore")
        self.assertFalse(self.calls)

    def test_low_space_never_blocks_recovery_of_a_stopped_role(self):
        self.nodes["web"]["State"]["Running"] = False
        with patch.object(self.adapter, "program_budget", side_effect=host.InsufficientSpace) as budget:
            self.adapter.do("program-restore")
        budget.assert_not_called()
        self.assertEqual(self.calls, [("stop", ["web"]), ("up", ["web"]), ("verify", self.roles)])

    def test_running_original_is_verified_without_another_outage(self):
        self.adapter.program_op("program-restore")
        self.assertEqual(self.checked, self.roles)
        self.assertEqual(self.calls, [("verify", self.roles)])

    def test_only_replaced_or_stopped_roles_are_restarted(self):
        for changed in ("new", "stopped", "unhealthy"):
            with self.subTest(changed=changed):
                self.calls.clear()
                self.checked.clear()
                node = self.nodes["api"]
                node["Image"] = self.adapter.image("api", self.adapter.new if changed == "new" else self.adapter.old)
                node["State"]["Running"] = changed != "stopped"
                node["State"]["Health"]["Status"] = "unhealthy" if changed == "unhealthy" else "healthy"
                self.adapter.program_op("program-restore")
                self.assertEqual(self.checked, self.roles)
                self.assertEqual(self.calls, [("stop", ["api"]), ("up", ["api"]), ("verify", self.roles)])

    def test_already_restored_but_unreachable_is_not_restarted_on_speculation(self):
        def unavailable(*args):
            raise ValueError("synthetic probe failure")

        self.adapter.program_ready = unavailable
        with self.assertRaises(ValueError):
            self.adapter.program_op("program-restore")
        self.assertFalse(self.calls)

    def test_missing_baseline_role_or_changed_mount_cannot_authorize_recovery(self):
        for key in ("missing", "mount", "marker", "worker", "foreign"):
            with self.subTest(key=key):
                self.calls.clear()
                receipt = json.loads(json.dumps(self.baseline))
                if key == "missing":
                    receipt["live"]["roles"].pop()
                if key == "mount":
                    receipt["mounts"]["api"] = ["other"]
                self.receipt.write_text(json.dumps(receipt))
                self.marker.write_text("invalid" if key == "marker" else "1")
                self.nodes["import-worker"]["RestartCount"] = int(key == "worker")
                self.nodes["web"]["Image"] = "unexpected" if key == "foreign" else self.adapter.image("web", self.adapter.old)
                with self.assertRaises(ValueError):
                    self.adapter.program_op("program-restore")
                self.assertFalse(self.calls)

    def pointer_fixture(self):
        a = self.adapter
        a.pointer = a.dir.parent.parent / "images"
        a.pointer.mkdir()
        current = a.pointer / "current-images.env"
        rollback = a.pointer / "rollback-images.env"
        current.write_bytes(a.pointertext(a.old).encode())
        a.pointer_matches = host.Host.pointer_matches.__get__(a)
        a.program_public = lambda target: self.assertIs(target, a.new)
        a.running_receipt = a.program_ready = lambda target, roles: {"checked": target["revision"]}
        (a.dir / "program-healthy").write_text(json.dumps(a.running_receipt(a.new, self.roles)))
        return current, rollback

    def test_current_write_failure_preserves_prior_rollback(self):
        current, rollback = self.pointer_fixture()
        previous = b"prior image reference"
        rollback.write_bytes(previous)

        def write(path, data):
            if path == current:
                raise OSError("synthetic interruption")
            path.write_bytes(data.encode())

        with patch.object(host, "durable", write), self.assertRaises(OSError):
            self.adapter.program_op("program-commit")
        self.adapter.pointer_matches(self.adapter.old)
        self.assertEqual(rollback.read_bytes(), previous)

    def test_recovery_completes_only_the_recorded_pointer_change(self):
        current, rollback = self.pointer_fixture()
        a = self.adapter
        before = b"previous deployment"
        writes = []

        def write(path, data):
            writes.append(path)
            if path == rollback:
                raise OSError("synthetic interruption")
            path.write_bytes(data.encode())

        for had_previous in (False, True):
            with self.subTest(had_previous=had_previous):
                (a.dir / "program-pointers").unlink(missing_ok=True)
                current.write_bytes(a.pointertext(a.old).encode())
                rollback.unlink(missing_ok=True)
                if had_previous:
                    rollback.write_bytes(before)
                with patch.object(host, "durable", write), self.assertRaises(OSError):
                    a.program_op("program-commit")
                a.pointer_matches(a.new)
                self.assertNotIn(before, (a.dir / "program-pointers").read_bytes())
                rollback.write_bytes(b"other deployment")
                with patch.object(host, "durable", write), self.assertRaises(ValueError):
                    a.program_op("program-committed")
                self.assertEqual(rollback.read_bytes(), b"other deployment")
                if had_previous:
                    rollback.write_bytes(before)
                else:
                    rollback.unlink()
                writes.clear()

                def repair(path, data):
                    writes.append(path)
                    path.write_bytes(data.encode())

                with patch.object(host, "durable", repair):
                    a.program_op("program-committed")
                    a.program_op("program-committed")
                self.assertEqual(writes.count(rollback), 1)
                self.assertNotIn(current, writes)
                self.assertEqual(rollback.read_bytes(), a.pointertext(a.old).encode())
                self.assertFalse(self.calls)

    def test_confirmed_version_without_matching_recovery_proof_is_not_enough(self):
        current, rollback = self.pointer_fixture()
        a = self.adapter
        current.write_bytes(a.pointertext(a.new).encode())
        rollback.write_bytes(b"other deployment")
        with patch.object(host, "durable") as write, self.assertRaises(ValueError):
            a.program_op("program-committed")
        write.assert_not_called()
        self.assertFalse(self.calls)

    def test_matching_pointers_still_require_this_jobs_commit_record(self):
        current, rollback = self.pointer_fixture()
        a = self.adapter
        record = a.dir / "program-pointers"
        installed, retained = a.pointertext(a.new).encode(), a.pointertext(a.old).encode()
        rollback.write_bytes(b"previous deployment")
        with patch.object(host, "durable", lambda path, data: path.write_bytes(data.encode())):
            a.program_op("program-commit")
        intent = json.loads(record.read_bytes())
        self.assertEqual(intent, {
            "job": a.dir.name, "from": host.sha(retained), "to": host.sha(installed),
            "prior": host.sha(b"previous deployment"),
        })
        invalid = {
            "missing": None,
            "other-job": json.dumps(dict(intent, job="c" * 32)),
            "source": json.dumps({**intent, "from": host.sha(b"other")}),
            "target": json.dumps(dict(intent, to=host.sha(b"other"))),
            "missing-prior": json.dumps({k: v for k, v in intent.items() if k != "prior"}),
            "invalid-prior": json.dumps(dict(intent, prior="invalid")),
            "duplicate-job": '{"job":"other",' + json.dumps(intent)[1:],
            "extra": json.dumps(dict(intent, extra=True)),
        }
        for fault, raw in invalid.items():
            with self.subTest(fault=fault), patch.object(host, "durable") as write:
                if raw is None:
                    record.unlink(missing_ok=True)
                else:
                    record.write_text(raw)
                with self.assertRaises(ValueError):
                    a.program_op("program-committed")
                write.assert_not_called()
                self.assertEqual(current.read_bytes(), installed)
                self.assertEqual(rollback.read_bytes(), retained)
                self.assertFalse(self.calls)

    def test_program_commit_rechecks_runtime_after_public_probe(self):
        current, rollback = self.pointer_fixture()
        a = self.adapter
        a.program_public = lambda target: setattr(a, "fingerprint", lambda: "changed")
        with patch.object(host, "durable") as write, self.assertRaises(ValueError):
            a.program_op("program-commit")
        write.assert_not_called()
        self.assertEqual(current.read_bytes(), a.pointertext(a.old).encode())
        self.assertFalse(rollback.exists())

    def test_previous_pointer_must_be_an_ordinary_file(self):
        current, rollback = self.pointer_fixture()
        a = self.adapter
        rollback.mkdir()
        with patch.object(host, "durable") as write, self.assertRaises(ValueError):
            a.program_op("program-commit")
        write.assert_not_called()
        self.assertEqual(current.read_bytes(), a.pointertext(a.old).encode())
        self.assertTrue(rollback.is_dir())


if __name__ == "__main__":
    unittest.main()
