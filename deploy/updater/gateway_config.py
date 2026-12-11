"""Root-local admission for an already reviewed second TLS ingress (Python >=3.6).

This module never edits nginx, the site's environment, application data or the
updater's state. No URL, path, digest or command comes from a web request.
The coordinator owns the cross-file intent, locks and state CAS.
"""

import copy
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import stat
import subprocess
import tempfile
import time
from urllib.parse import urlsplit


def require(condition):
    if not condition:
        raise ValueError("gateway configuration is not admissible")


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def checksum(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def proof_shape(value):
    fields(value, "before_host after_host before_fp after_fp alias approval")
    require(
        all(checksum(value[key]) for key in ("before_host", "after_host", "before_fp", "after_fp", "approval"))
        and value["before_host"] != value["after_host"]
        and value["before_fp"] != value["after_fp"]
        and dns_origin(value["alias"])
    )


def fields(value, names):
    require(isinstance(value, dict) and set(value) == set(names.split()))


def decode(blob):
    def distinct(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs))
        return result

    return json.loads(blob.decode("utf-8"), object_pairs_hook=distinct)


def path_of(value):
    require(isinstance(value, str) and re.fullmatch(r"/[A-Za-z0-9_.+/-]{1,511}", value))
    path = Path(value)
    require(str(path) == value and ".." not in path.parts and not value.startswith("//"))
    return path


def dns_origin(value):
    require(isinstance(value, str) and 0 < len(value) <= 267)
    u = urlsplit(value)
    require(
        u.scheme == "https"
        and u.hostname
        and not (u.username or u.password or u.path or u.query or u.fragment)
    )
    name = u.hostname
    require(
        len(name) <= 253
        and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in name.split("."))
    )
    require(u.port is None or 0 < u.port < 65536)
    require(value == "https://" + name + (":" + str(u.port) if u.port and u.port != 443 else ""))
    return value


def origins(cfg):
    """Existing single-origin installations retain their original contract."""
    main = cfg["origin"].rstrip("/")
    if "ingress_binding" not in cfg:
        return (main,)
    binding = cfg["ingress_binding"]
    if type(binding.get("version")) is int and binding["version"] == 1:
        fields(binding, "version alias site approval_sha256")
        require(checksum(binding["approval_sha256"]))
        alias = dns_origin(binding["alias"])
        aliases = (alias,)
    else:
        fields(binding, "version alias site approval_sha256 approval_file")
        require(
            type(binding["version"]) is int
            and binding["version"] == 2
            and checksum(binding["approval_sha256"])
        )
        approval_file = path_of(binding["approval_file"])
        require(
            approval_file.parent == Path("/etc/chat-reader/updater")
            and approval_file.name == "gateway-approval-" + binding["approval_sha256"] + ".json"
        )
        aliases = (dns_origin(binding["alias"]),)
    require(str(path_of(binding["site"])) in cfg["protected_files"])
    require(
        urlsplit(dns_origin(main)).hostname not in {urlsplit(alias).hostname for alias in aliases}
        and len(set(aliases)) == len(aliases)
    )
    return (main,) + aliases


def secure_dir(path):
    require(path.is_absolute())
    for parent in reversed((path,) + tuple(path.parents)):
        s = parent.lstat()
        require(stat.S_ISDIR(s.st_mode) and s.st_uid == 0 and not s.st_mode & 0o022)


def read_file(path, private=False, limit=2 << 20):
    secure_dir(path.parent)
    fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        s = os.fstat(fd)
        require(
            stat.S_ISREG(s.st_mode)
            and s.st_uid == 0
            and s.st_nlink == 1
            and not s.st_mode & (0o177 if private else 0o022)
            and s.st_size <= limit
        )
        data = f.read(limit + 1)
        end = os.fstat(fd)
        require(
            len(data) == s.st_size
            and end.st_ctime_ns == s.st_ctime_ns
            and os.path.samestat(end, path.lstat())
        )
        return data


def replace_host(path, old, new):
    """CAS underneath the coordinator/adapter locks; keep mode, group & SELinux label."""
    require(read_file(path) == old)
    before = path.lstat()
    attrs = set(os.listxattr(str(path), follow_symlinks=False))
    require(attrs <= {"security.selinux"})
    fd, name = tempfile.mkstemp(prefix=".gateway-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            os.fchown(f.fileno(), before.st_uid, before.st_gid)
            os.fchmod(f.fileno(), stat.S_IMODE(before.st_mode))
            for attr in attrs:
                label = os.getxattr(str(path), attr, follow_symlinks=False)
                if attr not in os.listxattr(name) or os.getxattr(name, attr) != label:
                    os.setxattr(name, attr, label)
            f.write(new)
            f.flush()
            os.fsync(f.fileno())
        require(read_file(path) == old and before.st_ctime_ns == path.lstat().st_ctime_ns)
        os.replace(name, str(path))
        d = os.open(str(path.parent), os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        try:
            os.fsync(d)
        finally:
            os.close(d)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def nginx_dump():
    """Check nginx's default, effective on-disk config. Never log config contents.

    A dump is *not* evidence of a live fence: the adapter independently tests
    both public origins before it stops writers and before it reopens ingress.
    """
    cmd = ["nginx", "-T", "-c", "/etc/nginx/nginx.conf"]
    with subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C"},
    ) as proc:
        data = bytearray()
        deadline = time.monotonic() + 20
        try:
            with selectors.DefaultSelector() as sel:
                sel.register(proc.stdout, selectors.EVENT_READ)
                while True:
                    remaining = deadline - time.monotonic()
                    require(remaining > 0 and sel.select(remaining))
                    chunk = os.read(proc.stdout.fileno(), 65536)
                    if not chunk:
                        break
                    require(len(chunk) + len(data) <= 16 << 20)
                    data.extend(chunk)
            require(proc.wait(timeout=max(0.01, deadline - time.monotonic())) == 0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    # Each entry is the original file, prefixed by nginx's own source header.
    require(not re.search(rb"(?im)^nginx:.*conflicting server name", bytes(data)))
    pieces = re.split(rb"(?m)^# configuration file (/[^\r\n]+):\n", bytes(data))
    files = dict(zip(pieces[1::2], pieces[2::2]))
    require(len(files) > 0 and 1 + 2 * len(files) == len(pieces))
    return files


# Deliberately a constrained reader, not a replacement nginx parser. nginx -T
# remains the syntax check; unrecognised forms in the approved site fail closed.
_token = re.compile(r"""\s+|#[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[{};]|(?:\\.|[^\s{};'"\#\\])+""")


def directives(blob):
    src = blob.decode("utf-8")
    pos, head, tree, stack = 0, [], [], []
    for m in _token.finditer(src):
        require(m.start() == pos)
        pos = m.end()
        s = m.group()
        if s.isspace() or s.startswith("#"):
            continue
        if s == "{":
            require(head and len(stack) < 32)
            child = []
            tree.append((tuple(head), child))
            stack.append(tree)
            tree, head = child, []
        elif s == "}":
            require(stack and not head)
            tree = stack.pop()
        elif s == ";":
            require(head)
            tree.append((tuple(head), None))
            head = []
        else:
            head.append(s[1:-1] if s.startswith(("'", '"')) else s)
    require(pos == len(src) and not head and not stack)
    return tree


def walk(tree):
    for line, body in tree:
        yield line, body
        if body is not None:
            yield from walk(body)


def values(tree, name):
    return [line[1:] for line, body in tree if line[0] == name and body is None]


def http_redirect_only(nodes, names):
    for line, sub in nodes:
        if line[0] in ("listen", "server_name") and sub is None:
            continue
        if line[0] == "if":
            require(
                sub
                and len(line) == 4
                and line[1:3] == ("($host", "=")
                and line[3].endswith(")")
                and line[3][:-1] in names
            )
            require(all(cmd[0][0] == "return" for cmd in sub))
            http_redirect_only(sub, names)
            continue
        require(line[0] == "return" and sub is None)
        if line[1:] not in (("404",), ("444",)):
            require(
                len(line) == 3
                and line[1] in ("301", "302", "307", "308")
                and line[2] in {"https://" + n + "$request_uri" for n in set(names) | {"$host"}}
            )
    require(any(line[0] == "return" and sub is None for line, sub in nodes))


def site_closure(site, main, alias, fence, trusted, added, load):
    names = {urlsplit(main).hostname, urlsplit(alias).hostname}
    seen, edges = set(), set()
    top = directives(load(site))
    require(all(line == ("server",) and body is not None for line, body in top))
    servers = [body for _, body in top]
    require(2 <= len(servers) <= 4)
    tls_listeners, route_shapes = [], []
    for body in servers:
        ids, listen = values(body, "server_name"), values(body, "listen")
        require(len(ids) == 1 and ids[0] and set(ids[0]) <= names and listen and all(listen))
        if not any("ssl" in row for row in listen):
            require(all(re.fullmatch(r"(?:[0-9.]+:|\[::\]:)?80", r[0]) for r in listen))
            http_redirect_only(body, names)
            continue
        require(len(ids[0]) == 1 and ids[0][0] not in seen and all("ssl" in row for row in listen))
        relevant = main if ids[0][0] == urlsplit(main).hostname else alias
        port = str(urlsplit(relevant).port or 443)
        require(any(row[0].rsplit(":", 1)[-1] == port for row in listen))
        seen.add(ids[0][0])
        tls_listeners.append(sorted(tuple(v for v in row if v != "default_server") for row in listen))
        for key in ("ssl_certificate", "ssl_certificate_key"):
            paths = values(body, key)
            require(len(paths) == 1 and len(paths[0]) == 1)
            path_of(paths[0][0])  # Cert/key bytes are not logged, pinned or copied.
        require(values(body, "include").count((str(fence),)) == 1)
        # Other than host/listeners/certificate paths both TLS servers must
        # actually apply the same directives, in the same order.
        route_shapes.append(
            [
                (line, sub)
                for line, sub in body
                if line[0] not in ("listen", "server_name", "ssl_certificate", "ssl_certificate_key")
            ]
        )

        def descend(nodes, active):
            for line, sub in walk(nodes):
                if line[0] != "include":
                    continue
                require(sub is None and len(line) == 2)
                child = path_of(line[1])
                require(child in trusted and child not in active and len(active) < 20)
                if child not in edges:
                    edges.add(child)
                    descend(directives(load(child)), active | {child})

        descend(body, {site})
    require(seen == names and tls_listeners[0] == tls_listeners[1] and route_shapes[0] == route_shapes[1])
    require(added <= edges)
    return edges


class Gateway:
    def __init__(self, host, etc, lib):
        self.host, self.etc, self.lib = host, Path(etc), Path(lib)

    def _measure(self, expected=None):
        h, etc = self.host, self.etc
        raw = read_file(etc / "gateway-approval.json", private=True, limit=16384)
        plan = decode(raw)
        fields(plan, "version primary alias site enrolled_site_sha256 site_sha256 host_sha256 includes")
        require(type(plan["version"]) is int and plan["version"] == 1)
        main, alias = dns_origin(plan["primary"]), dns_origin(plan["alias"])
        require(main == h.origin and urlsplit(main).hostname != urlsplit(alias).hostname)
        require(all(checksum(plan[key]) for key in ("enrolled_site_sha256", "site_sha256", "host_sha256")))
        hostfile, site = etc / "host.json", path_of(plan["site"])
        old = read_file(etc / "gateway-before-host.json", private=True)
        require(digest(old) == plan["host_sha256"])
        cfg = decode(old)
        require("ingress_binding" not in cfg and cfg["origin"].rstrip("/") == main)
        old_paths = [path_of(name) for name in cfg["protected_files"]]
        fence = self.lib / "nginx.conf"
        require(
            len(set(old_paths)) == len(old_paths)
            and site in old_paths
            and fence in old_paths
            and site != fence
        )
        old_site = read_file(etc / "gateway-before.conf", private=True)
        require(digest(old_site) == plan["enrolled_site_sha256"] and plan["site_sha256"] != digest(old_site))
        actual = {}

        def load(path):
            if path not in actual:
                actual[path] = read_file(path)
            return actual[path]

        require(digest(load(site)) == plan["site_sha256"])
        changes = plan["includes"]
        require(isinstance(changes, list) and len(changes) == 2)
        more = []
        for row in changes:
            fields(row, "path sha256")
            p = path_of(row["path"])
            require(p not in old_paths + more and p.suffix == ".conf" and checksum(row["sha256"]))
            more.append(p)
        require(1 < len(old_paths) <= 128)
        edges = site_closure(site, main, alias, fence, set(old_paths + more), set(more), load)
        for path, row in zip(more, changes):
            require(digest(load(path)) == row["sha256"])
        dump = nginx_dump()
        for path in edges | {site}:
            part = dump.get(os.fsencode(str(path)))
            require(part is not None and part in (load(path), load(path) + b"\n", load(path) + b"\n\n"))
        bind = dict(version=1, alias=alias, site=str(site), approval_sha256=digest(raw))
        after = dict(cfg, protected_files=[str(p) for p in old_paths + more], ingress_binding=bind)
        new = (json.dumps(after, indent=2, sort_keys=True) + "\n").encode()
        current = read_file(hostfile)
        require(current in (old, new) and decode(current) == h.cfg)
        prefix = h._fingerprint_runtime()  # actual containers, Compose, mounts, PG and UID

        def compute(paths, hostbytes, sitebytes):
            view, acc = copy.copy(h), prefix.copy()
            view.nginx = paths
            for path in view.config_paths():
                data = hostbytes if path == hostfile else sitebytes if path == site else load(path)
                acc.update(hashlib.sha256(data).digest())
            return acc.hexdigest()

        proof = dict(
            before_host=digest(old),
            after_host=digest(new),
            before_fp=compute(old_paths, old, old_site),
            after_fp=compute(old_paths + more, new, load(site)),
            alias=alias,
            approval=digest(raw),
        )
        if expected is None:
            require(current == old and h.fp == proof["before_fp"])
        else:
            require(
                expected == proof
                and (h.fp == proof["before_fp"] or (current == new and h.fp == proof["after_fp"]))
            )
        return proof, old, new, current

    def audit(self):
        return self._measure()[0]

    def verify_accepted(self, expected):
        return self._verify_current_state_proof(expected)

    def _rotation_plan(self, allow_expired=False):
        raw = read_file(self.etc / "gateway-rotation-approval.json", private=True, limit=16384)
        plan = decode(raw)
        fields(
            plan,
            "version primary alias site enrolled_site_sha256 site_sha256 host_sha256 "
            "previous_approval_sha256 previous_fp includes expires",
        )
        now = int(time.time())
        require(
            type(plan["version"]) is int
            and plan["version"] == 1
            and type(plan["expires"]) is int
            and plan["expires"] > 0
            and plan["expires"] <= now + 86400
            and (allow_expired or plan["expires"] > now)
        )
        return raw, plan

    def _rotation_snapshots(self, approval_sha):
        require(checksum(approval_sha))
        prefix = "gateway-rotation-" + approval_sha
        return self.etc / (prefix + "-before-host.json"), self.etc / (prefix + "-before.conf")

    def _rotation_measure(self, expected=None, allow_expired=False, previous_proof=None):
        h, etc = self.host, self.etc
        require(previous_proof is not None and (not allow_expired or expected is not None))
        raw, plan = self._rotation_plan(allow_expired=allow_expired)
        main, alias = dns_origin(plan["primary"]), dns_origin(plan["alias"])
        require(
            main == h.origin
            and urlsplit(main).hostname != urlsplit(alias).hostname
            and checksum(plan["enrolled_site_sha256"])
            and checksum(plan["site_sha256"])
            and checksum(plan["host_sha256"])
            and checksum(plan["previous_approval_sha256"])
            and checksum(plan["previous_fp"])
            and plan["previous_fp"] == h.fp
        )

        hostfile = etc / "host.json"
        before_host_path, before_site_path = self._rotation_snapshots(digest(raw))
        old = read_file(before_host_path, private=True)
        require(digest(old) == plan["host_sha256"])
        cfg = decode(old)
        require(
            isinstance(cfg, dict)
            and cfg["origin"].rstrip("/") == main
            and "ingress_binding" in cfg
            and origins(cfg) == (main, dns_origin(cfg["ingress_binding"]["alias"]))
        )
        binding = cfg["ingress_binding"]
        require(binding["alias"] != alias)

        if binding.get("version") == 1:
            fields(binding, "version alias site approval_sha256")
            previous_approval = etc / "gateway-approval.json"
            previous_fields = (
                "version primary alias site enrolled_site_sha256 site_sha256 host_sha256 includes"
            )
        else:
            fields(binding, "version alias site approval_sha256 approval_file")
            previous_approval = path_of(binding["approval_file"])
            previous_fields = (
                "version primary alias site enrolled_site_sha256 site_sha256 host_sha256 "
                "previous_approval_sha256 previous_fp includes expires"
            )
        previous_raw = read_file(previous_approval, private=True, limit=16384)
        require(
            digest(previous_raw) == binding["approval_sha256"] == plan["previous_approval_sha256"]
        )
        previous = decode(previous_raw)
        prior_includes = previous.get("includes")
        require(
            set(previous) == set(previous_fields.split())
            and type(previous["version"]) is int
            and previous["version"] == 1
            and previous["primary"] == main
            and previous["alias"] == binding["alias"]
            and previous["site"] == binding["site"]
            and previous.get("site_sha256") == plan["enrolled_site_sha256"]
            and isinstance(prior_includes, list)
            and len(prior_includes) <= 32
        )

        old_site = read_file(before_site_path, private=True)
        require(digest(old_site) == plan["enrolled_site_sha256"])
        site = path_of(plan["site"])
        require(site == path_of(binding["site"]))
        fence = self.lib / "nginx.conf"
        old_paths = [path_of(name) for name in cfg["protected_files"]]
        require(fence in old_paths and site in old_paths and len(set(old_paths)) == len(old_paths))
        prior_include_paths = []
        for row in prior_includes:
            fields(row, "path sha256")
            path = path_of(row["path"])
            require(path not in (site, fence) and path not in prior_include_paths)
            prior_include_paths.append(path)
        require(set(prior_include_paths) <= set(old_paths))
        stable_paths = set(old_paths) - set(prior_include_paths)

        # Reconstruct the exact currently registered state from the captured
        # old host/site plus the live non-site files. This works both before
        # host.json changes and after a crash between host.json and state.json.
        previous_view = copy.copy(h)
        previous_view.cfg = cfg
        previous_view.nginx = old_paths
        previous_view.origins = (main, dns_origin(binding["alias"]))
        previous_view.fp = plan["previous_fp"]
        Gateway(previous_view, etc, self.lib)._verify_current_state_proof(
            previous_proof,
            allow_staged_site=True,
            host_bytes=old,
            site_bytes=old_site,
        )

        changes = plan["includes"]
        require(isinstance(changes, list) and len(changes) <= 32)
        included = []
        for row in changes:
            fields(row, "path sha256")
            path = path_of(row["path"])
            require(path not in (site, fence) and path not in included and checksum(row["sha256"]))
            included.append(path)
        target_paths = sorted(stable_paths | {site, fence} | set(included), key=str)
        require(
            len(target_paths) == len(stable_paths) + len(set(included) - stable_paths)
            and site in stable_paths
            and fence in stable_paths
        )
        actual = {}

        def load(path):
            if path not in actual:
                actual[path] = read_file(path)
            return actual[path]

        require(digest(load(site)) == plan["site_sha256"])
        edges = site_closure(
            site,
            main,
            alias,
            fence,
            set(target_paths),
            set(included),
            load,
        )
        require(edges == set(included) | {fence})
        for path, row in zip(included, changes):
            require(digest(load(path)) == row["sha256"])
        dump = nginx_dump()
        for path in set(target_paths) | edges:
            part = dump.get(os.fsencode(str(path)))
            require(part is not None and part in (load(path), load(path) + b"\n", load(path) + b"\n\n"))

        approval_sha = digest(raw)
        approval_file = etc / ("gateway-approval-" + approval_sha + ".json")
        new_binding = dict(
            version=2,
            alias=alias,
            site=str(site),
            approval_sha256=approval_sha,
            approval_file=str(approval_file),
        )
        new = dict(
            cfg,
            protected_files=[str(path) for path in target_paths],
            ingress_binding=new_binding,
        )
        new_bytes = (json.dumps(new, indent=2, sort_keys=True) + "\n").encode()
        current = read_file(hostfile)
        current_cfg = decode(current)
        require(
            current in (old, new_bytes)
            and current_cfg in (cfg, new)
            and current_cfg == h.cfg
        )

        prefix = h._fingerprint_runtime()

        def compute(hostbytes):
            view, acc = copy.copy(h), prefix.copy()
            view.cfg = decode(hostbytes)
            view.nginx = target_paths
            for path in view.config_paths():
                data = (
                    hostbytes
                    if path == hostfile
                    else load(path)
                )
                acc.update(hashlib.sha256(data).digest())
            return acc.hexdigest()

        proof = dict(
            before_host=digest(old),
            after_host=digest(new_bytes),
            before_fp=plan["previous_fp"],
            after_fp=compute(new_bytes),
            alias=alias,
            approval=approval_sha,
        )
        if expected is None:
            require(current == old)
        else:
            require(
                expected == proof
                and h.fp == proof["before_fp"]
                and current in (old, new_bytes)
            )
        return proof, old, new_bytes, current, raw, approval_file, target_paths

    def audit_rotation(self, current_proof):
        proof_shape(current_proof)
        return self._rotation_measure(previous_proof=current_proof)[0]

    def _verify_current_state_proof(
        self, expected, allow_staged_site=False, host_bytes=None, site_bytes=None
    ):
        proof_shape(expected)
        cfg = self.host.cfg if host_bytes is None else decode(host_bytes)
        require(isinstance(cfg, dict) and "ingress_binding" in cfg)
        binding = cfg["ingress_binding"]
        version = binding.get("version")
        if version == 1:
            fields(binding, "version alias site approval_sha256")
            approval_file = self.etc / "gateway-approval.json"
            approval_fields = (
                "version primary alias site enrolled_site_sha256 site_sha256 host_sha256 includes"
            )
        else:
            fields(binding, "version alias site approval_sha256 approval_file")
            require(type(version) is int and version == 2)
            approval_file = path_of(binding["approval_file"])
            approval_fields = (
                "version primary alias site enrolled_site_sha256 site_sha256 host_sha256 "
                "previous_approval_sha256 previous_fp includes expires"
            )
        main, alias = dns_origin(cfg["origin"].rstrip("/")), dns_origin(binding["alias"])
        require(
            origins(cfg) == (main, alias)
            and main == self.host.origin
            and expected["alias"] == alias
            and expected["approval"] == binding["approval_sha256"]
        )
        site = path_of(binding["site"])
        fence = self.lib / "nginx.conf"
        approval = read_file(approval_file, private=True, limit=16384)
        require(digest(approval) == binding["approval_sha256"])
        enrolled = decode(approval)
        require(
            set(enrolled) == set(approval_fields.split())
            and type(enrolled["version"]) is int
            and enrolled["version"] == 1
            and enrolled["primary"] == main
            and enrolled["alias"] == alias
            and enrolled["site"] == binding["site"]
            and checksum(enrolled["site_sha256"])
        )
        if version == 1:
            require(
                checksum(enrolled["enrolled_site_sha256"])
                and checksum(enrolled["host_sha256"])
                and expected["before_host"] == enrolled["host_sha256"]
                and isinstance(enrolled["includes"], list)
                and len(enrolled["includes"]) == 2
            )
        else:
            require(
                all(
                    checksum(enrolled[key])
                    for key in ("enrolled_site_sha256", "host_sha256", "previous_approval_sha256", "previous_fp")
                )
                and type(enrolled["expires"]) is int
                and enrolled["expires"] > 0
                and expected["before_host"] == enrolled["host_sha256"]
                and expected["before_fp"] == enrolled["previous_fp"]
            )
            before_host_path, before_site_path = self._rotation_snapshots(expected["approval"])
            previous_host = read_file(before_host_path, private=True)
            previous_site = read_file(before_site_path, private=True)
            require(
                digest(previous_host) == enrolled["host_sha256"]
                and digest(previous_site) == enrolled["enrolled_site_sha256"]
            )
            previous_cfg = decode(previous_host)
            previous_binding = (
                previous_cfg.get("ingress_binding") if isinstance(previous_cfg, dict) else None
            )
            previous_origins = origins(previous_cfg) if isinstance(previous_cfg, dict) else ()
            require(
                isinstance(previous_cfg, dict)
                and previous_cfg["origin"].rstrip("/") == main
                and isinstance(previous_binding, dict)
                and previous_binding.get("approval_sha256") == enrolled["previous_approval_sha256"]
                and previous_binding.get("site") == binding["site"]
                and previous_binding.get("alias") != alias
                and previous_origins[0] == main
            )
            previous_paths = [path_of(name) for name in previous_cfg["protected_files"]]
            require(
                site in previous_paths
                and fence in previous_paths
                and len(set(previous_paths)) == len(previous_paths)
            )
            previous_path = self.etc / (
                "gateway-approval-" + enrolled["previous_approval_sha256"] + ".json"
            )
            try:
                previous_raw = read_file(previous_path, private=True, limit=16384)
            except FileNotFoundError:
                previous_raw = read_file(self.etc / "gateway-approval.json", private=True, limit=16384)
            require(digest(previous_raw) == enrolled["previous_approval_sha256"])
            previous = decode(previous_raw)
            previous_version = previous.get("version")
            if type(previous_version) is int and previous_version == 1:
                fields(
                    previous,
                    "version primary alias site enrolled_site_sha256 site_sha256 host_sha256 includes",
                )
            else:
                fields(
                    previous,
                    "version primary alias site enrolled_site_sha256 site_sha256 host_sha256 "
                    "previous_approval_sha256 previous_fp includes expires",
                )
                require(type(previous_version) is int and previous_version == 2)
            require(
                previous["primary"] == main
                and previous["alias"] != alias
                and previous_binding["alias"] == previous["alias"]
                and previous["site"] == binding["site"]
                and previous["site_sha256"] == enrolled["enrolled_site_sha256"]
            )
        protected = [path_of(name) for name in cfg["protected_files"]]
        require(site in protected and fence in protected and len(set(protected)) == len(protected))
        rows = enrolled["includes"]
        require(isinstance(rows, list) and len(rows) <= 32)
        included = []
        for row in rows:
            fields(row, "path sha256")
            path = path_of(row["path"])
            require(path not in (site, fence) and path not in included and checksum(row["sha256"]))
            included.append(path)
        if version == 1:
            require(all(path in protected for path in included))
            target_paths = protected
        else:
            previous_rows = decode(previous_raw)["includes"]
            previous_include_paths = []
            for row in previous_rows:
                fields(row, "path sha256")
                path = path_of(row["path"])
                require(path not in (site, fence) and path not in previous_include_paths)
                previous_include_paths.append(path)
            stable_paths = set(previous_paths) - set(previous_include_paths)
            require(set(previous_include_paths) <= set(previous_paths))
            target_paths = sorted(stable_paths | {site, fence} | set(included), key=str)
            require(
                len(target_paths) == len(stable_paths) + len(set(included) - stable_paths)
                and protected == target_paths
                and self.host.nginx == target_paths
            )

        actual = {}

        def load(path):
            if path == site and site_bytes is not None:
                return site_bytes
            if path not in actual:
                actual[path] = read_file(path)
            return actual[path]

        accepted_site = load(site)
        require(digest(accepted_site) == enrolled["site_sha256"])
        edges = site_closure(site, main, alias, fence, set(target_paths), set(included), load)
        if version == 1:
            require(set(included) <= edges)
        else:
            require(edges == set(included) | {fence})
        for path, row in zip(included, rows):
            require(digest(load(path)) == row["sha256"])
        if not allow_staged_site:
            require(site_bytes is None and digest(read_file(site)) == enrolled["site_sha256"])
            dump = nginx_dump()
            paths_to_verify = set(edges) | {site}
            if version == 2:
                paths_to_verify.update(target_paths)
            for path in paths_to_verify:
                part = dump.get(os.fsencode(str(path)))
                require(part is not None and part in (load(path), load(path) + b"\n", load(path) + b"\n\n"))

        current_host = read_file(self.etc / "host.json") if host_bytes is None else host_bytes
        require(expected["after_host"] == digest(current_host))
        acc = self.host._fingerprint_runtime()
        for path in self.host.config_paths():
            data = (
                current_host
                if path == self.etc / "host.json"
                else accepted_site
                if path == site
                else read_file(path)
            )
            acc.update(hashlib.sha256(data).digest())
        require(acc.hexdigest() == self.host.fp)
        return expected

    def accept_rotation(self, expected, previous_proof, resume=False):
        proof, old, new, current, approval, approval_file, target_paths = self._rotation_measure(
            expected, allow_expired=resume, previous_proof=previous_proof
        )
        try:
            existing = read_file(approval_file, private=True, limit=16384)
            require(existing == approval)
        except FileNotFoundError:
            fd, tmp_name = tempfile.mkstemp(prefix=".gateway-approval-", dir=str(self.etc))
            try:
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(approval)
                    f.flush()
                    os.fsync(f.fileno())
                try:
                    os.link(tmp_name, str(approval_file), follow_symlinks=False)
                except FileExistsError:
                    require(read_file(approval_file, private=True, limit=16384) == approval)
                dirfd = os.open(str(self.etc), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                try:
                    os.fsync(dirfd)
                finally:
                    os.close(dirfd)
            finally:
                os.unlink(tmp_name)
        if current == old:
            replace_host(self.etc / "host.json", old, new)
        cfg = decode(read_file(self.etc / "host.json"))
        require(cfg == decode(new) and origins(cfg) == (self.host.origin, proof["alias"]))
        live = copy.copy(self.host)
        live.cfg = cfg
        live.nginx = target_paths
        require(live.fingerprint() == proof["after_fp"])
        return proof

    def _verify_rotated(self, expected):
        return self._verify_current_state_proof(expected)

    def accept(self, expected):
        require(isinstance(expected, dict))
        proof, old, new, current = self._measure(expected)
        path = self.etc / "host.json"
        if current == old:
            replace_host(path, old, new)
        cfg = decode(read_file(path))
        require(cfg == decode(new) and origins(cfg) == (self.host.origin, proof["alias"]))
        live = copy.copy(self.host)
        live.cfg = cfg
        live.nginx = [path_of(name) for name in cfg["protected_files"]]
        require(live.fingerprint() == proof["after_fp"])
        return proof
