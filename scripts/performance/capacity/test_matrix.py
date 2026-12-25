"""Isolated tests: no network, Docker, live app or PostgreSQL. Keep all temporary data under TEMP."""

import ast
from contextlib import contextmanager
import gzip
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock
from urllib.parse import parse_qs, urlsplit

import fixture
import monitor
import probe
import run_matrix
from samples import Sample, ident, js, jsonl, zipped, info
from source_inputs import BASELINE, check_identity, walk
from truth import Reject


class Contracts(unittest.TestCase):
    def test_limits(self):
        for tier in (256, 512, 1024):
            args = run_matrix.create_args("sha256:" + "f" * 64, Path("/tmp/isolated"), "a" * 24, tier)
            self.assertEqual(args.count("--network=none"), 1)
            for option in (
                "--cgroupns=private",
                "--cpu-period=100000",
                "--cpu-quota=100000",
                f"--memory={tier}m",
                f"--memory-swap={tier}m",
            ):
                self.assertIn(option, args)
            self.assertFalse(any(a.startswith(("--privileged", "--volumes-from", "--publish")) for a in args))
            self.assertIn("type=volume,dst=/var/lib/postgresql/data", args)
            self.assertNotIn("docker.sock", str(args))

    def test_local_refusal(self):
        with patch.dict("os.environ", {}, clear=True), patch("subprocess.run", side_effect=AssertionError):
            with self.assertRaises(Reject):
                run_matrix.check_host()

    def test_ownership(self):
        owner = run_matrix.Owned("b" * 24, {})
        owner.cid = "d" * 64
        with patch(
            "run_matrix.command",
            return_value=json.dumps([owner.cid, {"reader.matrix.owner": "x"}, {}, "none", []]),
        ) as run:
            with self.assertRaises(Reject):
                owner.remove()
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.args[0][0], "inspect")

    def test_mismatched_input(self):
        with self.assertRaises(ValueError):
            check_identity("baseline", "b" * 40, "x")
        with self.assertRaises(ValueError):
            check_identity("candidate", "workspace", "x")
        with self.assertRaises(ValueError):
            check_identity("candidate", "workspace", "x", "y")
        check_identity("baseline", BASELINE, "x")
        check_identity("candidate", "workspace", "x", "x")

    def test_skip_secrets(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            for name in (".env", ".env.local", "token.pem", "secret.key", "test.log", "keep.ts"):
                (base / name).touch()
            self.assertEqual(list(walk(base, base)), [base / "keep.ts"])

    def test_kernel_events(self):
        m = dict(memory_events={}, swap=0, free={"runner": monitor.FLOOR + 1})
        self.assertIsNone(monitor.stop_reason(m, 900, False))
        self.assertEqual(monitor.stop_reason(m, 9001, False), "observation_timeout")
        self.assertEqual(monitor.stop_reason(m, 1, True), "service_exited")
        self.assertEqual(monitor.stop_reason(dict(m, free={"runner": 1}), 1, False), "disk_protection")
        self.assertEqual(monitor.stop_reason(dict(m, swap=12), 1, False), "swap_contract")
        self.assertEqual(
            monitor.stop_reason(dict(m, memory_events={"oom_kill": 2}), 1, True), "cgroup_oom_kill"
        )
        self.assertNotEqual(monitor.classify("service_exited"), "oom")
        self.assertNotEqual(monitor.classify("IMPORT_RESOURCE_WAIT_EXPIRED"), "observation_stopped")

    def test_roles(self):
        names = {
            monitor.role(*x)
            for x in [
                ("postgres", ""),
                ("nginx", ""),
                ("python", "python -B -m uvicorn app.main:app"),
                ("python", "python -B -m app.workers.import_worker"),
                ("next-server (v", ""),
            ]
        }
        self.assertEqual(names, monitor.ROLES)

    def test_pair(self):
        first = {
            "tree_sha256": "1",
            "tier_mib": 512,
            "input_sha256": fixture.SHA,
            "status": "passed",
            "elapsed_s": 8,
            "group_memory_peak": 56,
            "stage_stats": {"upload": {"seconds": 4}},
        }
        second = dict(first, tree_sha256="2", elapsed_s=6)
        self.assertFalse(run_matrix.compare(first, {**second, "status": "oom"})["comparable"])
        self.assertFalse(run_matrix.compare(first, first)["comparable"])
        with self.assertRaises(Reject):
            run_matrix.compare(first, {**second, "tier_mib": 256})
        data = run_matrix.compare(first, second)
        self.assertEqual(data["elapsed"]["percent"], -25)

    def test_script_syntax(self):
        root = Path(__file__).parent
        for f in root.glob("*.py"):
            ast.parse(f.read_text(encoding="utf-8-sig"))
        boot = (root / "boot.sh").read_text(encoding="utf-8-sig")
        ast.parse(boot.split("<<'PY'")[1].split("\nPY\n")[0])
        for name in (
            "app.workers.import_worker",
            "nginx",
            "server.js",
            "uvicorn",
            "postgres -h",
            "20261219_0074",
        ):
            self.assertIn(name, boot)

    def test_http(self):
        run = Mock(work=Path("."), phase="analysis")
        p = probe.Probe(run, "simulated")
        with patch("probe.Local") as local:
            r = local.return_value.getresponse.return_value.__enter__.return_value
            r.getheaders.return_value = [("Set-Cookie", "chat_reader_session=synthetic; HttpOnly; Path=/")]
            r.status = 200
            r.read.return_value = b'{"ok":true}'
            r.length = 0
            self.assertTrue(p.get("/api/health")["ok"])
            self.assertEqual(p.session, "chat_reader_session=synthetic")
            r.status = 413
            r.read.return_value = b'{"detail":{"failure":{"code":"FILE_TOO_LARGE"}}}'
            with self.assertRaises(Reject) as err:
                p.get("/api/adaptive-import/sessions")
            self.assertEqual(err.exception.code, "http_413_FILE_TOO_LARGE")
            r.status = 200
            r.length = 100
            with self.assertRaises(Reject):
                p.get("/api/health")

    def test_queued_and_expired(self):
        run = Mock(work=Path("."))
        p = probe.Probe(run, "synthetic")
        p.get = Mock(
            side_effect=[
                {
                    "state": "ANALYZING",
                    "phase": "waiting_resources",
                    "resource_wait": {"reason": "UPLOAD_MEMORY_PRESSURE", "next_retry_at": "t1"},
                },
                {"state": "ANALYZING", "phase": "checking"},
                {"state": "FAILED", "failure": {"code": "IMPORT_RESOURCE_WAIT_EXPIRED"}},
            ]
        )
        with patch("probe.time.sleep"):
            with self.assertRaises(Reject) as failure:
                p.poll(ident(1), "analysis")
        self.assertEqual(failure.exception.code, "IMPORT_RESOURCE_WAIT_EXPIRED")
        self.assertEqual(p.get.call_count, 3)
        self.assertEqual(run.log.call_args.kwargs["retry_deadlines"], 1)

    def test_synthetic_chain(self):
        with tempfile.TemporaryDirectory() as folder:
            r = FakeRun(Path(folder))
            s = Sample(project=False)
            p = Synthetic(r, s)

            def stream(result, hashes):
                hashes.extend(s.spec.hashes)
                result.update(sha256=s.spec.sha)
                yield s.source

            with patch.multiple(
                probe,
                N=3,
                LENGTH=len(s.source),
                EACH=6,
                SHA=s.spec.sha,
                Spec=lambda *args: s.spec,
                replay=stream,
            ):
                p.execute()
            self.assertEqual(
                r.phases,
                [
                    "login",
                    "upload",
                    "analysis",
                    "preview",
                    "confirm",
                    "commit",
                    "canonical",
                    "reader_first",
                    "reader_locate",
                    "search",
                    "position",
                    "attachments",
                    "attachment_content_sample",
                    "markdown",
                    "canjson",
                    "offline_initial_generate",
                    "offline_initial_download",
                    "offline_initial_readback",
                    "offline_unchanged_generate",
                    "offline_unchanged_download",
                    "offline_unchanged_readback",
                ],
            )
            self.assertEqual(p.downloads, 2)
            self.assertEqual(p.object_reads, 3)


class FakeRun:
    def __init__(self, work):
        self.work = work
        self.phases = []
        (self.work / "data" / "offline").mkdir(parents=True)

    @contextmanager
    def stage(self, name):
        self.phases.append(name)
        yield

    def log(self, *args, **kwargs):
        pass

    def guard(self):
        pass


class Synthetic(probe.Probe):
    def __init__(self, r, s):
        super().__init__(r, "test-only")
        self.s = s
        self.downloads = 0
        self.object_reads = 0
        self.truth = s.truth()

    def database(self, t):
        t.bind(self.s.rows, self.s.counts)

    def get(self, route, method="GET", **kw):
        s = self.s
        path = urlsplit(route).path
        query = parse_qs(urlsplit(route).query)
        if path == "/api/auth/session":
            return dict(authenticated=bool(self.session), user_id=ident(50))
        if path == "/api/auth/login":
            self.session = "synthetic"
            return dict(authenticated=True, user_id=ident(50))
        if path == "/api/adaptive-import/sessions":
            sent = b"".join(kw["stream"])
            assert len(sent) == int(kw["headers"]["Content-Length"]) and s.source in sent
            return dict(import_id=s.sid, sources=[dict(artifact_id=s.zipid, byte_size=len(s.source))])
        if path.endswith("/source-preview"):
            return dict(
                import_id=s.sid,
                group_id=ident(90),
                conversation_count=1,
                sources=[dict(archive=dict(artifact_id=s.zipid, sha256=s.spec.sha, path="conversation.md"))],
                preview=dict(message_count=6, title=s.title, messages=[None] * 12),
            )
        if path.endswith("sessions/" + s.sid):
            return dict(
                state="READY",
                group_count=1,
                conversation_count=1,
                message_count=6,
                total_bytes=len(s.source),
                groups=[dict(id=ident(90))],
                updated_at="v1",
            )
        if path.endswith("/commit"):
            return dict(import_id=s.sid)
        if path.endswith("/status"):
            return dict(status="committed", conversation_count=1, message_count=6, conversation_ids=[s.cid])
        if path.startswith("/api/tasks/"):
            return dict(status="committed")
        if path == "/api/conversations/" + s.cid:
            return s.summary
        if path.endswith("/reader-turn"):
            k = self.truth.mid.lookup(query["anchor_message_id"][0], "mock", 0) - 1 if query else 0
            return dict(start_offset=k, end_offset=k + 2, total_messages=6, items=s.messages[k : k + 2])
        if path == "/api/search":
            i = int(query["q"][0].split(" ")[-1][:-1])
            return dict(items=[dict(conversation_id=s.cid, message_id=self.truth.mid[i * 2])])
        if path.endswith("/reading-position"):
            if method == "PUT":
                self.pos = dict(**kw["data"], conversation_id=s.cid, revision=1)
                return self.pos
            return dict(position=self.pos)
        if path == "/api/offline/catalog":
            return dict(revision="rev", conversations=[dict(id=s.cid, revision=s.rev)])
        if path == "/api/offline/packages":
            known = kw["data"]["known_revisions"].get(s.cid)
            self.jid = ident(1000 + self.downloads)
            self.zip = zipped(s.entries(known, self.pos))
            (self.run.work / "data" / "offline" / f"offline-conversation-{self.jid}.crpkg").write_bytes(
                self.zip
            )
            return dict(job_id=self.jid, package_id=ident(3000 + self.downloads))
        if path.startswith("/api/offline/packages/"):
            return dict(
                scope="conversation",
                scope_id=s.cid,
                job_id=self.jid,
                catalog_revision="rev",
                conversation_count=int(not self.downloads),
                **info(self.zip),
            )
        raise AssertionError("unhandled route")

    @contextmanager
    def request(self, route):
        if route.endswith("/attachments"):
            data = js({"items": self.s.api})
        elif route.endswith("/content"):
            data = self.s.data[self.truth.aid.lookup(route.split("/")[-2], "sample", 0)]
            self.object_reads += 1
        elif route.endswith("/markdown"):
            data = self.s.md
        elif route.endswith("compression=gzip"):
            data = gzip.compress(jsonl(self.s.records()))
        elif route.endswith("/download"):
            data = self.zip
            self.downloads += 1
        else:
            raise AssertionError("unknown download")
        yield io.BytesIO(data)
