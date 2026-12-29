"""Portable guard tests. File ownership, nginx -T and cutover are tested in the Linux lab."""
import copy
import hashlib
import importlib.util
import inspect
import json
import os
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
NEXT_ALIAS = "https://files.example.test"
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


class Registration(unittest.TestCase):
    def test_observation_binds_both_images_ingress_and_primary_without_cutover(self):
        with tempfile.TemporaryDirectory() as directory:
            h = Mock(spec=host.Host)
            h.dir, h.pointer = None, Path(directory).resolve()
            h.old = {"schema": "0074", "revision": "active"}
            h.new = {"schema": "0074", "revision": "fallback"}
            h.origins = (MAIN, ALIAS)
            h.schema.return_value = "0074"
            h.sql.return_value = "12345|67890"
            h.fingerprint.return_value = h.inventory.return_value.fingerprint.return_value = "a" * 64
            h.protected.return_value = {"postgres": {"data": "db"}}
            h.ctr.side_effect = lambda role: role
            h.pointertext.side_effect = lambda r: r["revision"]
            current, previous = h.pointer / "current-images.env", h.pointer / "rollback-images.env"
            current.write_bytes(b"active")
            previous.write_bytes(b"fallback")
            with patch.object(host, "GATE", h.pointer / "maintenance"):
                result = json.loads(host.Host.registration(h))
                self.assertEqual(result["fingerprint"], h.fingerprint.return_value)
                self.assertEqual(len(result["instance"]), 64)
                h.registered_gateway.assert_called_once()
                h.exact_env.assert_called_once()
                h.health.assert_called_once_with(h.old)
                h.program_public.assert_called_once_with(h.old)
                self.assertEqual([call.args for call in h.image.call_args_list],
                                 [(role, h.new) for role in host.ROLES])
                self.assertEqual(h.unpatched.call_count, 3)
                h.sql.return_value = "12345|67891"
                self.assertNotEqual(json.loads(host.Host.registration(h))["instance"], result["instance"])
                for failure in ("missing-primary", "drift", "schema", "alias", "gate", "rollback"):
                    with self.subTest(failure=failure):
                        h.sql.return_value = "" if failure == "missing-primary" else "12345|67890"
                        h.inventory.return_value.fingerprint.return_value = ("b" if failure == "drift" else "a") * 64
                        h.schema.return_value = "0073" if failure == "schema" else "0074"
                        h.registered_gateway.side_effect = ValueError if failure == "alias" else None
                        if failure == "gate":
                            host.GATE.touch()
                        if failure == "rollback":
                            previous.write_bytes(b"other")
                        with self.assertRaises(ValueError):
                            host.Host.registration(h)
                        host.GATE.unlink(missing_ok=True)
                self.assertEqual(current.read_bytes(), b"active")
                self.assertEqual(previous.read_bytes(), b"other")
                h.up.assert_not_called()
                h.commit_pointers.assert_not_called()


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

    def rotation_fixture(self):
        etc, lib = P("/etc/chat-reader/updater"), P("/usr/local/lib/chat-reader-updater")
        site_path, fence = P("/etc/nginx/sites-enabled/reader.conf"), lib / "nginx.conf"
        a, b, c, d = (P("/etc/nginx/conf.d/" + n + ".conf") for n in ("a", "b", "c", "d"))

        def pair(alias, includes):
            value = site("reader.example.test") + site(alias)
            value = value.replace(b"/lib/fence.conf", str(fence).encode())
            value = value.replace(b"/etc/a.conf", str(includes[0]).encode())
            return value.replace(b"/etc/b.conf", str(includes[1]).encode())

        old_site, next_site = pair("archive.example.test", (a, b)), pair("files.example.test", (c, d))
        stable_nginx = P("/etc/nginx/nginx.conf")
        old_host = {
            "origin": MAIN,
            "protected_files": [str(site_path), str(fence), str(stable_nginx), str(a), str(b)],
        }
        previous_raw = json.dumps(
            {
                "version": 1,
                "primary": MAIN,
                "alias": ALIAS,
                "site": str(site_path),
                "enrolled_site_sha256": g.digest(site("reader.example.test").replace(
                    b"/lib/fence.conf", str(fence).encode()
                )),
                "site_sha256": g.digest(old_site),
                "host_sha256": "e" * 64,
                "includes": [
                    {"path": str(p), "sha256": g.digest(blob)}
                    for p, blob in ((a, b""), (b, b""))
                ],
            },
            sort_keys=True,
        ).encode()
        old_host["ingress_binding"] = {
            "version": 1,
            "alias": ALIAS,
            "site": str(site_path),
            "approval_sha256": g.digest(previous_raw),
        }
        old_host_bytes = json.dumps(old_host, sort_keys=True).encode()
        old_site_files = {
            site_path: old_site,
            fence: b"set $guard 1;",
            stable_nginx: b"events { worker_connections 128; }",
            a: b"",
            b: b"",
            c: b"",
            d: b"",
            P("/compose"): b"compose-baseline",
            etc / "host.json": old_host_bytes,
            etc / "gateway-before-host.json": old_host_bytes,
            etc / "gateway-before.conf": old_site,
            etc / "gateway-approval.json": previous_raw,
        }

        class H:
            origin = MAIN

            def __init__(self):
                self.cfg = old_host
                self.nginx = [P(x) for x in old_host["protected_files"]]

            def _fingerprint_runtime(self):
                return hashlib.sha256(b"fixed live runtime").copy()

            def config_paths(self):
                return [P("/compose"), etc / "host.json"] + self.nginx

            def fingerprint(self, site_override=None, host_override=None):
                acc = self._fingerprint_runtime()
                for path in self.config_paths():
                    blob = (
                        host_override
                        if path == etc / "host.json" and host_override is not None
                        else site_override
                        if path == site_path and site_override is not None
                        else old_site_files[path]
                    )
                    acc.update(hashlib.sha256(blob).digest())
                return acc.hexdigest()

        h = H()
        h.fp = h.fingerprint(site_override=old_site, host_override=old_host_bytes)
        old_proof = {
            "before_host": "e" * 64,
            "after_host": g.digest(old_host_bytes),
            "before_fp": "2" * 64,
            "after_fp": "3" * 64,
            "alias": ALIAS,
            "approval": g.digest(previous_raw),
        }
        rotation_plan = {
            "version": 1,
            "primary": MAIN,
            "alias": NEXT_ALIAS,
            "site": str(site_path),
            "enrolled_site_sha256": g.digest(old_site),
            "site_sha256": g.digest(next_site),
            "host_sha256": g.digest(old_host_bytes),
            "previous_approval_sha256": g.digest(previous_raw),
            "previous_fp": h.fp,
            "includes": [{"path": str(p), "sha256": g.digest(b"")} for p in (c, d)],
            "expires": int(g.time.time()) + 3600,
        }
        rotation_raw = json.dumps(rotation_plan, sort_keys=True).encode()
        rotation_before_host, rotation_before_site = g.Gateway(h, etc, lib)._rotation_snapshots(
            g.digest(rotation_raw)
        )
        old_site_files.update(
            {
                rotation_before_host: old_host_bytes,
                rotation_before_site: old_site,
                etc / "gateway-rotation-approval.json": rotation_raw,
                site_path: next_site,
            }
        )

        def read(path, **_):
            try:
                return old_site_files[path]
            except KeyError as exc:
                raise FileNotFoundError(str(path)) from exc

        def dump():
            return {
                os.fsencode(str(path)): old_site_files[path] + b"\n"
                for path in (site_path, fence, stable_nginx, c, d)
            }

        return {
            "etc": etc,
            "lib": lib,
            "files": old_site_files,
            "read": read,
            "dump": dump,
            "host": h,
            "previous": old_proof,
            "rotation_plan": rotation_plan,
            "rotation_before_host": rotation_before_host,
            "rotation_before_site": rotation_before_site,
            "old_site": old_site,
            "new_site": next_site,
            "host_bytes": old_host_bytes,
            "site_path": site_path,
            "fence": fence,
            "old_includes": (a, b),
            "new_includes": (c, d),
        }

    def test_no_origin_inference(self):
        self.assertEqual(g.origins({"origin": MAIN}), (MAIN,))
        binding = dict(version=1, alias=ALIAS, site=str(self.file), approval_sha256="a" * 64)
        cfg = dict(origin=MAIN, ingress_binding=binding, protected_files=[str(self.file)])
        self.assertEqual(g.origins(cfg), (MAIN, ALIAS))
        approval_sha = "b" * 64
        rotated = dict(
            version=2,
            alias=ALIAS,
            site=str(self.file),
            approval_sha256=approval_sha,
            approval_file="/etc/chat-reader/updater/gateway-approval-" + approval_sha + ".json",
        )
        self.assertEqual(g.origins(dict(cfg, ingress_binding=rotated)), (MAIN, ALIAS))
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
        for value in (
            "/etc/chat-reader/updater/gateway-approval-" + "c" * 64 + ".json",
            "/tmp/gateway-approval-" + approval_sha + ".json",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                g.origins(dict(cfg, ingress_binding=dict(rotated, approval_file=value)))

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

    def test_rotation_is_repeatable_and_recoverable_after_host_json_commit(self):
        fixture = self.rotation_fixture()
        h, etc, lib = fixture["host"], fixture["etc"], fixture["lib"]
        gateway = g.Gateway(h, etc, lib)
        with patch.object(g, "read_file", fixture["read"]), patch.object(g, "nginx_dump", fixture["dump"]):
            files = fixture["files"]
            for path in (
                P("/compose"),
                *fixture["old_includes"],
                *fixture["new_includes"],
                fixture["site_path"],
            ):
                original = files[path]
                files[path] = original + b"changed"
                with self.subTest(changed_path=str(path)), self.assertRaises(ValueError):
                    gateway.audit_rotation(fixture["previous"])
                files[path] = original
            bad_previous = dict(fixture["previous"], approval="a" * 64)
            with self.assertRaises(ValueError):
                gateway.audit_rotation(bad_previous)

            approval_path = etc / "gateway-rotation-approval.json"
            original_approval = files[approval_path]
            invalid_plan = dict(fixture["rotation_plan"], previous_fp="f" * 64)
            files[approval_path] = json.dumps(invalid_plan, sort_keys=True).encode()
            with self.assertRaises(ValueError):
                gateway.audit_rotation(fixture["previous"])
            files[approval_path] = original_approval

            first = gateway.audit_rotation(fixture["previous"])
            self.assertEqual(first["before_fp"], h.fp)
            proof, old, new, current, raw, approval_file, paths = gateway._rotation_measure(
                previous_proof=fixture["previous"]
            )
            self.assertEqual((proof, old, current), (first, fixture["host_bytes"], fixture["host_bytes"]))
            self.assertEqual(
                paths,
                sorted(
                    [
                        fixture["site_path"],
                        fixture["fence"],
                        P("/etc/nginx/nginx.conf"),
                    ]
                    + list(fixture["new_includes"]),
                    key=str,
                ),
            )

            files[approval_file] = raw

            def replace_host(path, before_bytes, after_bytes):
                self.assertEqual(path, etc / "host.json")
                self.assertEqual(files[path], before_bytes)
                files[path] = after_bytes

            with patch.object(g, "replace_host", replace_host):
                self.assertEqual(gateway.accept_rotation(first, fixture["previous"]), first)
                h.cfg = json.loads(files[etc / "host.json"])
                h.nginx = [P(p) for p in h.cfg["protected_files"]]
                # State is still pending with the before fingerprint, so an
                # exact retry must accept the already-written post-state.
                self.assertEqual(
                    gateway.accept_rotation(first, fixture["previous"], resume=True), first
                )

            # Simulate the only recoverable partial commit: host.json was
            # atomically replaced but the Go state CAS still records the old FP.
            resumed = gateway._rotation_measure(
                first, allow_expired=True, previous_proof=fixture["previous"]
            )
            self.assertEqual(resumed[0], first)
            self.assertEqual(resumed[3], new)
            with patch.object(
                g.time,
                "time",
                return_value=fixture["rotation_plan"]["expires"] + 1,
            ):
                with self.assertRaises(ValueError):
                    gateway._rotation_measure(first, previous_proof=fixture["previous"])
                expired_resume = gateway._rotation_measure(
                    first, allow_expired=True, previous_proof=fixture["previous"]
                )
                self.assertEqual(expired_resume[0], first)

            # After final state commit, the accepted approval remains verifiable.
            h.fp = h.fingerprint()
            self.assertEqual(gateway.verify_accepted(first), first)
            self.assertIn(P("/etc/nginx/nginx.conf"), h.nginx)
            stable_path = P("/etc/nginx/nginx.conf")
            stable_config = fixture["files"][stable_path]
            fixture["files"][stable_path] = stable_config + b"\n# unapproved drift"
            with self.assertRaises(ValueError):
                gateway.verify_accepted(first)
            fixture["files"][stable_path] = stable_config
            for snapshot in (
                fixture["rotation_before_host"],
                fixture["rotation_before_site"],
            ):
                saved = fixture["files"].pop(snapshot)
                with self.assertRaises((ValueError, FileNotFoundError)):
                    gateway.verify_accepted(first)
                fixture["files"][snapshot] = saved
            self.assertEqual(gateway.verify_accepted(first), first)

            # Later signed app configuration changes alter the live FP but do
            # not invalidate the accepted ingress proof.
            fixture["files"][P("/compose")] = b"compose-after-app-alias-update"
            h.fp = h.fingerprint()
            self.assertEqual(gateway.verify_accepted(first), first)

            # A second A→B→C rotation uses the current B proof and immutable
            # approval; it does not depend on the original v1 snapshot layout.
            host_b = fixture["files"][etc / "host.json"]
            site_b = fixture["files"][fixture["site_path"]]
            proof_b = first
            approval_b = fixture["files"][approval_file]
            c, d = fixture["new_includes"]
            e, f = P("/etc/nginx/conf.d/e.conf"), P("/etc/nginx/conf.d/f.conf")
            site_c = site("reader.example.test") + site("third.example.test")
            site_c = site_c.replace(b"/lib/fence.conf", str(fixture["fence"]).encode())
            site_c = site_c.replace(b"/etc/a.conf", str(e).encode()).replace(b"/etc/b.conf", str(f).encode())
            rotation_c = {
                "version": 1,
                "primary": MAIN,
                "alias": "https://third.example.test",
                "site": str(fixture["site_path"]),
                "enrolled_site_sha256": g.digest(site_b),
                "site_sha256": g.digest(site_c),
                "host_sha256": g.digest(host_b),
                "previous_approval_sha256": g.digest(approval_b),
                "previous_fp": h.fp,
                "includes": [{"path": str(p), "sha256": g.digest(b"")} for p in (e, f)],
                "expires": int(g.time.time()) + 3600,
            }
            rotation_c_raw = json.dumps(rotation_c, sort_keys=True).encode()
            before_host_c, before_site_c = gateway._rotation_snapshots(g.digest(rotation_c_raw))
            fixture["files"][before_host_c] = host_b
            fixture["files"][before_site_c] = site_b
            fixture["files"][etc / ("gateway-approval-" + g.digest(approval_b) + ".json")] = approval_b
            fixture["files"][etc / "gateway-rotation-approval.json"] = rotation_c_raw
            fixture["files"][fixture["site_path"]] = site_c
            fixture["files"][e] = fixture["files"][f] = b""

            def dump_c():
                return {
                    os.fsencode(str(path)): fixture["files"][path] + b"\n"
                    for path in (
                        fixture["site_path"],
                        fixture["fence"],
                        P("/etc/nginx/nginx.conf"),
                        e,
                        f,
                    )
                }

            with patch.object(g, "nginx_dump", dump_c):
                second = gateway.audit_rotation(proof_b)
            self.assertEqual(second["before_fp"], h.fp)
            self.assertEqual(second["alias"], "https://third.example.test")


class Alias(unittest.TestCase):
    def test_exact_byte_and_resolved_compose_delta(self):
        with patch.object(host, "gateway_module", return_value=g):
            after = host.alias_compose(D, ALIAS)
            self.assertEqual(after, D + ('      PUBLIC_WEB_ORIGIN_ALIASES: "' + ALIAS + '"\n').encode())
            enrolled = D + ('      PUBLIC_WEB_ORIGIN_ALIASES: "' + ALIAS + '"\n').encode()
            rotated = host.alias_compose(enrolled, NEXT_ALIAS, ALIAS)
            self.assertEqual(
                rotated,
                D + ('      PUBLIC_WEB_ORIGIN_ALIASES: "' + NEXT_ALIAS + '"\n').encode(),
            )
            for previous in ("", NEXT_ALIAS, "https://other.example.test"):
                with self.subTest(previous=previous), self.assertRaises(ValueError):
                    host.alias_compose(enrolled, NEXT_ALIAS, previous)
            with self.assertRaises(ValueError):
                host.alias_compose(enrolled + enrolled.splitlines(keepends=True)[-1], NEXT_ALIAS, ALIAS)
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

        before_rotation = copy.deepcopy(before)
        for role in host.ALIAS_ROLES:
            before_rotation["services"][role]["environment"][host.ALIAS] = ALIAS
            projected["services"][role]["environment"][host.ALIAS] = NEXT_ALIAS
        host.check_delta(before_rotation, projected, NEXT_ALIAS, ALIAS)
        for previous in ("", NEXT_ALIAS, "https://other.example.test"):
            with self.subTest(previous=previous), self.assertRaises(ValueError):
                host.check_delta(before_rotation, projected, NEXT_ALIAS, previous)
        tampered = copy.deepcopy(projected)
        tampered["services"]["api"]["environment"][host.ALIAS] = ALIAS
        with self.assertRaises(ValueError):
            host.check_delta(before_rotation, tampered, NEXT_ALIAS, ALIAS)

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

    def test_identified_probes_keep_both_origins_build_and_no_redirect_checks(self):
        from urllib.error import HTTPError
        from urllib.request import HTTPRedirectHandler, ProxyHandler

        h = host.Host.__new__(host.Host)
        h.origins = MAIN, ALIAS
        seen = []
        marker = "a" * 64
        response = Mock(status=200, headers={"X-Chat-Reader-Build": marker})
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)

        def open_request(req, timeout):
            self.assertEqual(timeout, 6)
            seen.append(req.full_url)
            self.assertRegex(req.get_header("User-agent"), r"^Chat-Reader-Updater/[0-9.]+ ")
            self.assertEqual(req.get_header("Cache-control"), "no-cache, no-store")
            self.assertFalse(req.has_header("Authorization") or req.has_header("Cookie"))
            if req.get_method() == "POST":
                raise HTTPError(req.full_url, 503, "maintenance", {}, None)
            return response

        def opener(proxy, redirects):
            self.assertIsInstance(proxy, ProxyHandler)
            self.assertEqual(proxy.proxies, {})
            self.assertTrue(issubclass(redirects, HTTPRedirectHandler))
            self.assertIsNone(redirects().redirect_request(None, None, 302, "", {}, MAIN))
            return Mock(open=open_request)

        with patch.object(host.urllib.request, "build_opener", side_effect=opener):
            self.assertTrue(h.probe("/login", 200, marker))
            self.assertEqual(seen, [MAIN + "/login", ALIAS + "/login"])
            self.assertFalse(h.probe("/login", 200, "b" * 64))
            self.assertTrue(h.probe(host.APPEND_PROBE, 503, method="POST"))
            self.assertEqual(seen[-1], ALIAS + host.APPEND_PROBE)
            self.assertFalse(h.probe(host.APPEND_PROBE, 503, marker, "POST"))
            response.status = 403
            self.assertFalse(h.probe("/api/health", 200))

    def test_only_explicit_budget_refusal_means_disk_full(self):
        h = host.Host.__new__(host.Host)
        h.base, h.env = ROOT, {}
        budget = ["sh", host.LIB / "preflight_release_space.sh", "--retained-images"]
        with patch.object(host.subprocess, "run", return_value=Mock(returncode=73)) as call:
            with self.assertRaises(host.InsufficientSpace):
                h.run(budget, quiet=True)
            with self.assertRaises(ValueError) as other:
                h.run(["docker", "load"], quiet=True)
            self.assertNotIsInstance(other.exception, host.InsufficientSpace)
            call.return_value.returncode = 1
            with self.assertRaises(ValueError) as other:
                h.run(budget, quiet=True)
            self.assertNotIsInstance(other.exception, host.InsufficientSpace)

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
