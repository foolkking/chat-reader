"""Portable guard tests. File ownership, nginx -T and cutover are tested in the Linux lab."""
import copy
import hashlib
import importlib.util
import inspect
import json
from pathlib import Path, PurePosixPath
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]


def module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "deploy/updater" / (name + ".py"))
    out = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(out)
    return out


g, host = (module(name) for name in ("gateway_config", "host"))
P = PurePosixPath
MAIN, ALIAS = "https://reader.example.test", "https://archive.example.test"
D = b"    environment: &api-environment\n      PUBLIC_WEB_BASE_URL: ${PUBLIC_WEB_BASE_URL}\n"


def site(name, extra=""):
    return (
        """server {
listen 443 ssl;
server_name %s;
ssl_certificate /lab/cert.pem;
ssl_certificate_key /lab/key.pem;
include /lib/fence.conf;
include /etc/a.conf;
include /etc/b.conf;
%s
location / { proxy_pass http://reader; }
}
"""
        % (name, extra)
    ).encode()


class RootRefusalDiagnostic(unittest.TestCase):
    def test_location_is_the_rejecting_rule_not_the_shared_raise(self):
        private = "fixture-private-value-must-not-appear"
        for mod, rule, args in ((g, g.dns_origin, (private,)), (host, host.Host.role_image, ("api", {"revision": private}))):
            with self.subTest(rule=rule.__name__):
                try:
                    rule(*args)
                except ValueError as error:
                    location = host.refusal_location(error)
                else:
                    self.fail("invalid fixture accepted")
                source, lineno = location.split(":")
                self.assertEqual(source, Path(mod.__file__).name)
                lines, start = inspect.getsourcelines(rule)
                self.assertIn(int(lineno), range(start, start + len(lines)))
                self.assertNotIn(private, location)

    def test_unrelated_error_exposes_neither_path_nor_message(self):
        try:
            raise ValueError("fixture-private-value")
        except ValueError as error:
            self.assertEqual(host.refusal_location(error), "host.py:0")
        # A same-named file outside the installed adapter is not an approved rule.
        other = Path(host.__file__).parent / "unrelated" / "gateway_config.py"
        with self.assertRaises(ValueError):
            try:
                exec(compile("raise ValueError('synthetic')", str(other), "exec"), {})
            except ValueError as error:
                self.assertEqual(host.refusal_location(error), "host.py:0")
                raise


class Gateway(unittest.TestCase):
    def setUp(self):
        self.posix = patch.object(g, "Path", P)
        self.posix.start()
        self.addCleanup(self.posix.stop)
        self.file, self.fence, self.a, self.b = map(
            P, ("/etc/site", "/lib/fence.conf", "/etc/a.conf", "/etc/b.conf")
        )
        self.old = site("reader.example.test")
        self.site = self.old + site("archive.example.test")
        self.files = {self.file: self.site, self.fence: b"set $guard 1;", self.a: b"", self.b: b""}

    def closure(self):
        return g.site_closure(
            self.file, MAIN, ALIAS, self.fence, set(self.files), {self.a, self.b}, self.files.__getitem__
        )

    def test_no_origin_inference(self):
        self.assertEqual(g.origins({"origin": MAIN}), (MAIN,))
        binding = dict(version=1, alias=ALIAS, site=str(self.file), approval_sha256="a" * 64)
        cfg = dict(origin=MAIN, ingress_binding=binding, protected_files=[str(self.file)])
        self.assertEqual(g.origins(cfg), (MAIN, ALIAS))
        for value in (
            "http://archive.example.test",
            ALIAS + "/",
            ALIAS + "?",
            ALIAS + "#",
            MAIN,
            ALIAS + ":443",
            "https://user@archive.example.test",
            "https://*.example.test",
            "https://ARCHIVE.example.test",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                g.origins(dict(cfg, ingress_binding=dict(binding, alias=value)))

    def test_entire_include_graph_and_both_tls_sites(self):
        self.assertEqual(self.closure(), {self.fence, self.a, self.b})
        for bad in (
            self.old,
            self.site + site("third.test"),
            self.site + b"include /elsewhere;",
            self.old + site("archive.example.test", "proxy_set_header Extra different;"),
            self.old + site("archive.example.test").replace(b"include /lib/fence.conf;", b""),
            self.site.replace(b"443 ssl", b"8443 ssl"),
            self.site.replace(b"/etc/a.conf", b"/etc/*.conf"),
            self.site
            + b"server {listen 80; server_name reader.example.test; location / { proxy_pass http://reader; }}",
        ):
            self.files[self.file] = bad
            with self.subTest(bad=bad[-60:]), self.assertRaises(ValueError):
                self.closure()
        self.files[self.file] = self.site
        self.files[self.a] = b"include /etc/b.conf;"
        self.files[self.b] = b"include /etc/a.conf;"
        with self.assertRaises(ValueError):
            self.closure()

    def test_preimage_and_cas_do_not_accept_unreviewed_drift(self):
        etc, lib = P("/protected"), P("/lib")
        before = dict(origin=MAIN, protected_files=[str(self.file), str(lib / "nginx.conf")])
        self.fence = lib / "nginx.conf"
        sitebytes = self.site.replace(b"/lib/fence.conf", b"/lib/nginx.conf")
        oldsite = self.old.replace(b"/lib/fence.conf", b"/lib/nginx.conf")
        raw = json.dumps(before).encode()
        plan = dict(
            version=1,
            primary=MAIN,
            alias=ALIAS,
            site=str(self.file),
            enrolled_site_sha256=g.digest(oldsite),
            site_sha256=g.digest(sitebytes),
            host_sha256=g.digest(raw),
            includes=[dict(path=str(path), sha256=g.digest(self.files[path])) for path in (self.a, self.b)],
        )
        files = {
            self.file: sitebytes,
            self.a: b"",
            self.b: b"",
            self.fence: b"set $guard 1;",
            etc / "host.json": raw,
            etc / "gateway-before.conf": oldsite,
            etc / "gateway-before-host.json": raw,
            etc / "gateway-approval.json": json.dumps(plan).encode(),
            P("/compose"): b"unchanged",
        }

        class H:
            def _fingerprint_runtime(self):
                return hashlib.sha256(b"live roles, mounts and pg")

            def config_paths(self):
                return [P("/compose"), etc / "host.json"] + self.nginx

            def fingerprint(self):
                digest = self._fingerprint_runtime()
                for path in self.config_paths():
                    digest.update(hashlib.sha256(files[path]).digest())
                return digest.hexdigest()

        h = H()
        h.cfg, h.origin, h.nginx = before, MAIN, [self.file, self.fence]
        files[self.file] = oldsite
        h.fp = h.fingerprint()
        files[self.file] = sitebytes
        gw = g.Gateway(h, etc, lib)

        def read(path, **kw):
            return files[path]

        def replace(path, old, new):
            self.assertEqual(files[path], old)
            files[path] = new

        with patch.object(g, "read_file", read), patch.object(g, "replace_host", replace), patch.object(
            g,
            "nginx_dump",
            lambda: {str(p).encode(): files[p] + b"\n" for p in (self.file, self.a, self.b, self.fence)},
        ):
            proof = gw.audit()
            self.assertEqual(proof["before_fp"], h.fp)
            for path in (self.a, self.file, P("/compose"), etc / "host.json"):
                original = files[path]
                files[path] += b" "
                with self.subTest(path=path), self.assertRaises(ValueError):
                    gw.accept(proof)
                files[path] = original
            with self.assertRaises(ValueError):
                gw.accept(dict(proof, after_fp="f" * 64))
            self.assertEqual(gw.accept(proof), proof)
            h.cfg = json.loads(files[etc / "host.json"])
            h.nginx = [P(p) for p in h.cfg["protected_files"]]
            self.assertEqual(h.fingerprint(), proof["after_fp"])
            self.assertEqual(gw.accept(proof), proof)  # host.json written, Go state still old
            h.fp = proof["after_fp"]
            self.assertEqual(gw.accept(proof), proof)

    def test_approval_json_has_no_duplicate_keys(self):
        with self.assertRaises(ValueError):
            g.decode(b'{"includes":[{"path":"a","path":"b"}]}')


class Alias(unittest.TestCase):
    def test_exact_byte_and_resolved_compose_delta(self):
        with patch.object(host, "gateway_module", return_value=g):
            after = host.alias_compose(D, ALIAS)
            self.assertEqual(after, D + ('      PUBLIC_WEB_ORIGIN_ALIASES: "' + ALIAS + '"\n').encode())
            for invalid in (
                after,
                D + D,
                D.replace(b"&api-environment", b"&another"),
                D + b"  env_file: /data/env\n",
                D + b"include: /other.yml\n",
                D.replace(b"\n", b"\r\n"),
            ):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    host.alias_compose(invalid, ALIAS)
        before = {
            "services": {
                r: {"environment": {"PRIMARY": MAIN}, "image": "pinned"}
                for r in ("api", "migrate", "web", "import-worker")
            }
        }
        projected = copy.deepcopy(before)
        for r in host.ALIAS_ROLES:
            projected["services"][r]["environment"][host.ALIAS] = ALIAS
        host.check_delta(before, projected, ALIAS)
        for role, key, value in (
            ("web", "environment", {host.ALIAS: ALIAS}),
            ("migrate", "image", "other"),
            ("api", "ports", [443]),
            ("import-worker", "environment", {}),
        ):
            changed = copy.deepcopy(projected)
            changed["services"][role][key] = value
            with self.subTest(role=role), self.assertRaises(ValueError):
                host.check_delta(before, changed, ALIAS)

    def test_runtime_env_must_equal_signed_defaults_plus_compose(self):
        h = host.Host.__new__(host.Host)
        roles = host.ROLES + ("postgres",)
        env = ["PATH=/bin", "K=runtime"]
        nodes = [dict(Image=r, Config={"Env": env[:]}) for r in roles]
        h.nodes = lambda *a: nodes
        h.inspect = lambda _, ref: dict(Id=ref, Config={"Env": ["PATH=/bin", "K=default"]})
        h.image = lambda role, _: role
        h.images = lambda _: dict(API_IMAGE="a", WORKER_IMAGE="w", WEB_IMAGE="b")
        cfg = {
            "services": {
                r: dict(image=image, environment=dict(K="runtime"))
                for r, image in zip(roles + ("migrate",), ("a", "w", "b", "postgres", "a"))
            }
        }
        h.exact_env({}, cfg)
        for changed in (env + ["EXTRA=1"], env + env, ["PATH=/bin"], env + [host.ALIAS + "=" + ALIAS]):
            nodes[0]["Config"]["Env"] = changed
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                h.exact_env({}, cfg)

    def test_both_domains_must_really_fence_writes(self):
        h = host.Host.__new__(host.Host)
        h.origins = MAIN, ALIAS
        h.gate_owned = lambda: True
        seen = []

        def probe(origin, path, code, build, method):
            seen.append((origin, path, method))
            return (origin, path, method) != (ALIAS, host.APPEND_PROBE, "POST")

        h._probe_at = probe
        with self.assertRaises(ValueError):
            h.fenced()
        self.assertIn((MAIN, host.APPEND_PROBE, "POST"), seen)
        self.assertIn((ALIAS, host.APPEND_PROBE, "POST"), seen)

    def test_commit_and_unfence_must_use_matching_runtime_and_writers(self):
        h = host.Host.__new__(host.Host)
        h.old, h.new = {}, {}
        with tempfile.TemporaryDirectory() as tmp:
            h.dir = Path(tmp)
            h.pointer = h.dir
            (h.dir / "health-receipt").write_text('{"expected":true}')
            (h.dir / "writers").write_text("untouched")
            h.gate_owned = lambda: True
            h.running_receipt = lambda r: {"expected": True}
            h.writers = lambda: "changed"
            h.pointer_matches = Mock()
            with self.assertRaises(ValueError):
                h.commit_pointers()
            h.pointer_matches.assert_not_called()
            self.assertFalse((h.dir / "current-images.env").exists())

    def test_candidate_origin_probe_checks_denial_as_well_as_acceptance(self):
        h = host.Host.__new__(host.Host)
        h.new = {}
        h.origins = (MAIN, ALIAS)
        h.role_image = lambda *_: ("b" * 40, None)
        h.ctr = lambda role: role
        web = "200 " + host.sha(("reader:web:" + "b" * 40).encode())
        for replies, accepted in (
            ((web, "422\n422\n403"), True),
            ((web, "422\n403\n403"), False),
            ((web, "422\n422\n422"), False),
            (("200 old",), False),
        ):
            h.run = Mock(side_effect=replies)
            if accepted:
                h.origin_contract()
                args = h.run.call_args.args[0]
                self.assertEqual(args[-3:], [MAIN, ALIAS, "https://origin-check.invalid"])
            else:
                with self.assertRaises(ValueError):
                    h.origin_contract()

    def test_uncertain_opening_rearms_only_missing_fence(self):
        h = host.Host.__new__(host.Host)
        h.committed_configuration = Mock(side_effect=ValueError("changed"))
        with tempfile.TemporaryDirectory() as tmp:
            h.dir = Path(tmp) / ("a" * 32)
            gate = Path(tmp) / "maintenance"
            for owner in (None, "other"):
                if owner:
                    gate.write_text(owner)
                with patch.object(host, "GATE", gate), patch.object(host, "durable") as write:
                    with self.assertRaises(ValueError):
                        h.do("configuration-committed")
                    if owner:
                        write.assert_not_called()
                    else:
                        write.assert_called_once_with(gate, h.dir.name, 0o640)

    def test_private_backup_pair_rejects_changed_pointer(self):
        h = host.Host.__new__(host.Host)
        with tempfile.TemporaryDirectory() as tmp:
            h.pointer = Path(tmp)
            (h.pointer / "current-images.env").write_bytes(b"exact")
            (h.pointer / "rollback-images.env").write_bytes(b"unexpected")
            h.verified_config_backup = lambda _: {"current-images.env": b"exact"}
            h.commit_pointers = Mock()
            mod = Mock()
            mod.read_file = lambda path: path.read_bytes()
            with patch.object(host, "gateway_module", return_value=mod), self.assertRaises(ValueError):
                h.config_commit_pointers({})
            h.commit_pointers.assert_not_called()
            self.assertEqual((h.pointer / "rollback-images.env").read_bytes(), b"unexpected")


if __name__ == "__main__":
    unittest.main()
