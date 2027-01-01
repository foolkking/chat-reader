"""Installed root-owned adapter, compatible with host Python 3.6+. No remotely supplied commands.

Called only by the local daemon, never by HTTP. stdout is a bounded receipt; do not
log subprocess output (Compose config contains instance secrets).
"""

import hashlib
import gzip
import copy
import datetime
import functools
import http.client
import importlib.util
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import subprocess
import sys
import zlib
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, urlencode, urlsplit

ETC = Path("/etc/chat-reader/updater")
LIB = Path("/usr/local/lib/chat-reader-updater")
JOBS = Path("/var/lib/chat-reader-updater/jobs")
GATE = Path("/var/lib/chat-reader-update-progress/maintenance")
PROFILE = ETC / "program-profile.enabled"
SCRATCH = Path("/var/lib/chat-reader-program-scratch")
ROLES = ("api", "import-worker", "web")
DATA = {"/data/" + n for n in ("imports", "exports", "offline", "assets")}
ALIAS = "PUBLIC_WEB_ORIGIN_ALIASES"
ALIAS_ROLES = ("api", "migrate", "import-worker")
GATEWAY_OPS = ("gateway-audit", "gateway-accept", "gateway-rotate-audit", "gateway-rotate-accept")
APPEND_PROBE = "/api/conversations/00000000-0000-0000-0000-000000000000/append-imports"
PROBE_AGENT = "Chat-Reader-Updater/1.0 (+https://github.com/foolkking/chat-reader)"


class InsufficientSpace(ValueError):
    """Only an explicit capacity refusal may cross the adapter as exit 73."""


class PublicProbeFailed(ValueError):
    """No URLs, provider responses or credentials cross the control socket."""


class ImageAbsent(ValueError):
    """Only an explicit image lookup miss permits an unoccupied release tag."""


def docker_read(path):
    """Local host only. Avoid launching dozens of CLI processes for small read
    probes in the cutover window. No URL, verb or socket path is an API input."""

    # Without native overlay diff, Docker walks the complete filesystem before
    # replying. A cold scan on a small host can exceed the metadata RPC budget.
    # Keep this one read bounded and fail closed; never skip the core-file check.
    timeout = 120 if re.fullmatch(r"containers/[a-f0-9]{64}/changes", path) else 15

    class Local(http.client.HTTPConnection):
        def connect(self):
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.settimeout(timeout)
            self.sock.connect("/var/run/docker.sock")

    conn = Local("localhost", timeout=timeout)
    try:
        conn.request("GET", "/v1.41/" + path)
        response = conn.getresponse()
        if response.status == 404 and path.startswith("images/") and path.endswith("/json"):
            raise ImageAbsent()
        need(response.status == 200)
        data = response.read((16 << 20) + 1)
        need(len(data) <= (16 << 20))
        return json.loads(data)
    finally:
        conn.close()


def need(value):
    if not value:
        raise ValueError("guard")
    return value


def refusal_location(exc):
    # Only the last failing rule in the installed adapter, never its arguments
    # or exception text. A shared require()/need() line identifies no rule.
    location = "host.py:0"
    directory = os.path.dirname(os.path.abspath(__file__))
    allowed = {os.path.normcase(os.path.join(directory, name)): name for name in ("host.py", "gateway_config.py")}
    tb = exc.__traceback__
    while tb:
        code = tb.tb_frame.f_code
        name = allowed.get(os.path.normcase(os.path.abspath(code.co_filename)))
        if name and code.co_name not in ("need", "require"):
            location = "{}:{}".format(name, tb.tb_lineno)
        tb = tb.tb_next
    return location


def id_valid(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{32}", value)


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def distinct_json(blob):
    def distinct(pairs):
        result = dict(pairs)
        need(len(result) == len(pairs))
        return result

    return json.loads(blob, object_pairs_hook=distinct)


@functools.lru_cache(maxsize=1)
def gateway_module():
    # python -I: do not import from cwd, PYTHONPATH, or an adjacent .pyc.
    path = exact(LIB / "gateway_config.py")
    for directory in path.parents:
        s = directory.lstat()
        need(stat.S_ISDIR(s.st_mode) and s.st_uid == 0 and not s.st_mode & 0o022)
    s = path.lstat()
    need(s.st_uid == 0 and s.st_nlink == 1 and not s.st_mode & 0o022 and s.st_size <= 256 << 10)
    spec = importlib.util.spec_from_file_location("_reader_gateway", str(path))
    mod = importlib.util.module_from_spec(spec)
    exec(compile(path.read_bytes(), str(path), "exec"), mod.__dict__)
    return mod


def alias_compose(before, alias, previous_alias=""):
    # Only the exact enrolled plain mapping is supported. No generic YAML
    # editor or environment interpolation. Compose itself must also verify the
    # complete resolved document before AND after, for both signed releases.
    gateway_module().dns_origin(alias)
    anchor = b"    environment: &api-environment\n"
    key = b"      PUBLIC_WEB_BASE_URL: ${PUBLIC_WEB_BASE_URL}\n"
    alias_line = re.compile(br'(?m)^      PUBLIC_WEB_ORIGIN_ALIASES: "([^"\r\n]+)"\n')
    matches = list(alias_line.finditer(before))
    need(
        before.count(anchor) == before.count(key) == 1
        and len(matches) <= 1
        and before.count(ALIAS.encode()) == len(matches)
    )
    need(len(re.findall(br"(?m)^\s*['\"]?PUBLIC_WEB_BASE_URL['\"]?\s*:", before)) == 1)
    need(not re.search(br"(?m)^\s*['\"]?(?:include|extends|env_file|label_file|secrets|configs)['\"]?\s*:", before))
    body = before.split(anchor, 1)[1].split(key, 1)
    need(len(body) == 2 and all(line.startswith(b"      ") for line in body[0].splitlines()))
    line = b'      PUBLIC_WEB_ORIGIN_ALIASES: "' + alias.encode("ascii") + b'"\n'
    if not matches:
        need(previous_alias == "")
        return before.replace(key, key + line)
    current = matches[0].group(1).decode("ascii")
    gateway_module().dns_origin(current)
    need(previous_alias == current and previous_alias != alias)
    return before[:matches[0].start()] + line + before[matches[0].end():]


def check_delta(before, after, alias, previous_alias=""):
    want = copy.deepcopy(before)
    prior_values = []
    for role in ALIAS_ROLES:
        env = want["services"][role]["environment"]
        before_env = before["services"][role].get("environment") or {}
        need(isinstance(before_env, dict))
        if ALIAS in before_env:
            need(isinstance(before_env[ALIAS], str))
            prior_values.append(before_env[ALIAS])
        else:
            prior_values.append(None)
        env[ALIAS] = alias
    need(
        all(value is None for value in prior_values)
        or (
            all(isinstance(value, str) for value in prior_values)
            and len(set(prior_values)) == 1
            and prior_values[0] == previous_alias
        )
    )
    if all(value is None for value in prior_values):
        need(previous_alias == "")
    for role, service in before["services"].items():
        if role not in ALIAS_ROLES:
            need(ALIAS not in (service.get("environment") or {}))
    need(want == after)


def environment(entries):
    result = {}
    need(isinstance(entries, list))
    for item in entries:
        key, value = item.split("=", 1)
        need(re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", key) and key not in result)
        result[key] = value
    return result


def exact(path, kind="file"):
    p = Path(path)
    need(p.is_absolute() and p.resolve() == p and (p.is_file() if kind == "file" else p.is_dir()))
    return p


def configured_backups(value):
    """An explicit path enables maintenance snapshots; null/absent disables them."""
    need(value is None or isinstance(value, str))
    return exact(value, "dir") if value is not None else None


def durable(path, data, mode=0o600):
    raw = data if isinstance(data, bytes) else data.encode()
    pending = tempfile.NamedTemporaryFile(dir=str(path.parent), delete=False)
    owned = None
    try:
        with pending as f:
            owned = os.fstat(f.fileno())
            os.chmod(f.name, mode)
            if f.write(raw) != len(raw):
                raise OSError("short receipt write")
            f.flush()
            os.fsync(f.fileno())
        os.replace(pending.name, str(path))
    except Exception:
        # Never remove a replacement or mask the original storage failure.
        try:
            if owned and os.path.samestat(owned, os.lstat(pending.name)):
                os.unlink(pending.name)
        except OSError:
            pass
        raise
    # Once renamed the new pointer may already be live, even if syncing the
    # directory fails. Leave it in place for reconciliation with the host.
    fd = os.open(str(path.parent), os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def poll(check, seconds=150, timeout_error=ValueError):
    stop = time.monotonic() + seconds
    while True:
        if check():
            return
        if time.monotonic() >= stop:
            raise timeout_error("guard")
        time.sleep(0.3)


def measure_blob(reader, member, path, remaining):
    """Read once. A cached layer still has to match the signed uncompressed diff ID."""
    first = reader.read(min(64, member.size))
    need(not first.startswith(b"\x28\xb5\x2f\xfd"))  # unsupported zstd
    compressed = first.startswith(b"\x1f\x8b")
    decoder = zlib.decompressobj(31) if compressed else None
    digest = hashlib.sha256()
    oci = path.startswith("blobs/sha256/")
    encoded = hashlib.sha256() if compressed and oci else None
    # Only small, plain OCI documents are needed after this member.
    document = bytearray() if oci and not compressed and member.size <= 2 << 20 else None
    size = 0
    chunk = first
    while chunk:
        if encoded:
            encoded.update(chunk)
        while chunk:
            block = decoder.decompress(chunk, 1 << 20) if decoder else chunk
            size += len(block)
            need(size <= remaining)
            digest.update(block)
            if document is not None:
                document.extend(block)
            if not decoder:
                break
            need(not decoder.unused_data)
            chunk = decoder.unconsumed_tail
        chunk = reader.read(1 << 20)
    need(not decoder or decoder.eof)
    if oci:
        need(path == "blobs/sha256/" + (encoded or digest).hexdigest())
    return size, "sha256:" + digest.hexdigest(), document


def archive_admission(archive, release, measure_layers=False, retained=()):
    """Inspect without extraction. docker load must not overwrite any unrelated tags."""
    tags = {
        "chat-reader-" + role + ":" + release["revision"]: ("web" if role == "web" else "api")
        for role in (*ROLES, "migrate")
    }
    manifest = None
    configs = {}
    seen = set()
    total = 0
    index = None
    documents = {}
    load_budget = 0
    measured = {}
    with gzip.open(str(archive), "rb") as stream, tarfile.open(
        fileobj=stream, mode="r|", bufsize=1024 * 1024
    ) as data:
        for member in data:
            path = member.name
            if path.startswith("./"):
                path = path[2:]
            need(
                path not in seen
                and not path.startswith("/")
                and ".." not in path.split("/")
                and (member.isfile() or member.isdir())
                and len(seen) < 4096
            )
            seen.add(path)
            total += member.size
            need(total <= 32 * 1024**3)
            if not member.isfile():
                continue
            # OCI payloads can already be compressed inside docker save. Do not
            # use a guessed compression ratio to budget an unpacked image.
            if measure_layers and (path.startswith("blobs/sha256/") or path.endswith("layer.tar")):
                size, digest, raw = measure_blob(data.extractfile(member), member, path, (32 << 30) - load_budget)
                load_budget += size
                measured[path] = (size, digest)
                if raw is None:
                    continue
            elif member.size > 2 * 1024**2:
                continue
            else:
                raw = data.extractfile(member).read()
            if path.startswith("blobs/sha256/") and raw.lstrip().startswith(b"{"):
                digest = hashlib.sha256(raw).hexdigest()
                need(path == "blobs/sha256/" + digest)
                documents["sha256:" + digest] = json.loads(raw)
            if path == "manifest.json":
                manifest = json.loads(raw)
            elif path == "index.json":
                index = json.loads(raw)
            elif "sha256:" + hashlib.sha256(raw).hexdigest() in {
                i["config"] for i in release["images"].values()
            }:
                configs[path] = (hashlib.sha256(raw).hexdigest(), json.loads(raw))
        # Force the gzip trailer/CRC and count the real expanded bytes once, not
        # three separate whole-archive inflations before docker load.
        while stream.read(1024 * 1024):
            need(stream.tell() <= 32 * 1024**3)
        expanded = stream.tell()
        need(expanded <= 32 << 30)
    need(manifest and len(manifest) <= 4)
    if index is not None:
        roots = index["manifests"]
        need(index["schemaVersion"] == 2 and len(roots) == len(tags))
        names = set()
        for root in roots:
            annotations = root["annotations"]
            name = annotations["io.containerd.image.name"]
            need(name.startswith("docker.io/library/"))
            tag = name[len("docker.io/library/") :]
            need(tag in tags and tag not in names)
            names.add(tag)
            alt = annotations.get("org.opencontainers.image.ref.name")
            need(alt in (None, tag, name, release["revision"]))
            desc = documents[root["digest"]]
            need(desc["schemaVersion"] == 2)
            if "manifests" in desc:
                need(root["digest"] in release["images"][tags[tag]]["engine_ids"])
                choices = [
                    d
                    for d in desc["manifests"]
                    if d.get("platform") == {"os": "linux", "architecture": "amd64"}
                ]
                need(len(choices) == 1)
                desc = documents[choices[0]["digest"]]
            need(desc["config"]["digest"] == release["images"][tags[tag]]["config"])
            row = next(item for item in manifest if tag in item["RepoTags"])
            need(["blobs/sha256/" + v["digest"][7:] for v in desc["layers"]] == row["Layers"])
        need(names == set(tags))
    observed = set()
    for row in manifest:
        h, config = configs[row["Config"]]
        for tag in row["RepoTags"]:
            need(tag in tags and tag not in observed)
            observed.add(tag)
            im = release["images"][tags[tag]]
            need(
                "sha256:" + h == im["config"]
                and config["rootfs"]["diff_ids"] == im["rootfs"]
                and config["config"]["Labels"]["org.opencontainers.image.revision"] == release["revision"]
            )
        need(all(layer in seen for layer in row["Layers"]))
    need(observed == set(tags))
    if not measure_layers:
        return expanded
    # The engine may spool the complete outer tar. Charge new decompressed
    # chains separately, deduplicating only *identical prefixes*, not individual
    # diff IDs on unrelated parents. The compressed download is already on disk.
    chains = {tuple(r[:n]) for r in retained for n in range(1, len(r) + 1)}
    missing = 0
    for row in manifest:
        _, cfg = configs[row["Config"]]
        layers = cfg["rootfs"]["diff_ids"]
        need(len(layers) == len(row["Layers"]))
        for n, path in enumerate(row["Layers"], 1):
            need(path in measured and measured[path][1] == layers[n - 1])
            chain = tuple(layers[:n])
            if chain not in chains:
                missing += measured[path][0]
                chains.add(chain)
    return expanded + missing


class Host:
    def __init__(self, req, enroll=False):
        self.cfg = distinct_json(exact(ETC / "host.json").read_text())
        self.configuration = req.get("configuration")
        self.gateway_expected = req.get("gateway")
        self.gateway_previous = req.get("gateway_previous")
        self.gateway_resume = req.get("gateway_resume", False)
        need(type(self.gateway_resume) is bool)
        self.old, self.new = req["old"], req["next"]
        self.dir = None if enroll else exact(req["directory"], "dir")
        if self.dir:
            need(self.dir.parent == JOBS and re.fullmatch("[0-9a-f]{32}", self.dir.name))
        c = self.cfg
        self.project = need(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", c["project"])).group()
        self.base = exact(c["project_dir"], "dir")
        self.compose = exact(c["compose"])
        self.envfile = exact(c["env_file"])
        self.pointer = exact(c["release_state"], "dir")
        self.backups = configured_backups(c.get("backups"))
        self.origin = c["origin"].rstrip("/")
        u = urlsplit(self.origin)
        need(
            u.scheme == "https"
            and u.hostname
            and not (u.username or u.password or u.path or u.query or u.fragment)
        )
        self.origins = gateway_module().origins(c) if "ingress_binding" in c else (self.origin,)
        self.fp = req["fingerprint"]
        self.nginx = [exact(p) for p in c["protected_files"]]
        need(self.nginx)
        self.env = dict(
            PATH="/usr/sbin:/usr/bin:/sbin:/bin",
            HOME="/root",
            LANG="C",
            DOCKER_HOST="unix:///var/run/docker.sock",
            COMPOSE_PROJECT_NAME=self.project,
            COMPOSE_FILE=str(self.compose),
            COMPOSE_ENV_FILE=str(self.envfile),
            UPDATER_BATCH_READER="1",
            SOURCE_SHA=self.old["revision"],
        )
        if self.backups is not None:
            self.env.update(BACKUP_DIR=str(self.backups), BACKUP_DEDUPLICATE="0")
        self.env.update(self.images(self.old))
        self.refs = {}
        self.immutables = {}

    @staticmethod
    def images(r):
        images = {}
        for role, key in zip(ROLES, ("API_IMAGE", "WORKER_IMAGE", "WEB_IMAGE")):
            rev, _ = Host.role_image(role, r)
            images[key] = ("chat-reader-web:" if role == "web" else "chat-reader-api:") + rev
        return images

    @staticmethod
    def role_image(role, r):
        actual = r.get("installed_roles", {}).get(role)
        rev = actual["revision"] if actual else r["revision"]
        need(re.fullmatch("[a-f0-9]{40}", rev))
        return rev, actual["image"] if actual else r["images"]["web" if role == "web" else "api"]

    def run(self, args, env=None, timeout=300, quiet=False, input_bytes=None):
        cmd = subprocess.run(
            [str(x) for x in args],
            stdout=subprocess.DEVNULL if quiet else subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=str(self.base),
            env=dict(self.env, **(env or {})),
            timeout=timeout,
            **({"stdin": subprocess.DEVNULL} if input_bytes is None else {"input": input_bytes})
        )
        if cmd.returncode == 73 and args[:2] == ["sh", LIB / "preflight_release_space.sh"]:
            raise InsufficientSpace()
        need(cmd.returncode == 0)
        return "" if quiet else cmd.stdout.decode().strip()

    def dc(self, *args, **kw):
        return self.run(
            [
                "docker",
                "compose",
                "--project-directory",
                self.base,
                "-p",
                self.project,
                "--env-file",
                self.envfile,
                "-f",
                "-" if kw.get("input_bytes") is not None else self.compose,
                "-f",
                LIB / "api-socket.yml",
            ]
            + (["-f", LIB / "program-profile.yml"] if PROFILE.is_file() else [])
            + list(args),
            **kw,
        )

    def ctr(self, role):
        if role not in self.refs:
            rows = docker_read(
                "containers/json?"
                + urlencode(
                    {
                        "all": "1",
                        "filters": json.dumps({"label": ["com.docker.compose.project=" + self.project]}),
                    }
                )
            )
            for name in ROLES + ("postgres",):
                matches = [
                    r["Id"]
                    for r in rows
                    if r["Labels"].get("com.docker.compose.service") == name
                    and r["Labels"].get("com.docker.compose.oneoff", "").lower() == "false"
                ]
                need(len(matches) == 1 and re.fullmatch("[a-f0-9]{64}", matches[0]))
                self.refs[name] = matches[0]
        return self.refs[role]

    def inspect(self, kind, ref):
        # Lifetime: one fixed host operation only. Container state is never cached.
        if (kind, ref) in self.immutables:
            return self.immutables[(kind, ref)]
        prefix, suffix = {
            "container": ("containers/", "/json"),
            "image": ("images/", "/json"),
            "volume": ("volumes/", ""),
        }[kind]
        item = docker_read(prefix + quote(ref, safe="") + suffix)
        if kind in ("image", "volume"):
            self.immutables[(kind, ref)] = item
        return item

    def nodes(self, roles):
        rows = [self.inspect("container", self.ctr(k)) for k in roles]
        need(len(rows) == len(roles) and all(n["Id"] == self.ctr(k) for k, n in zip(roles, rows)))
        return rows

    def inventory(self):
        # Separate per-operation caches so structural checks can run alongside
        # startup without importing stale running/healthy state into its probes.
        other = copy.copy(self)
        other.refs = {}
        other.immutables = {}
        return other

    def sql(self, stmt):
        return self.run(
            [
                "docker",
                "exec",
                self.ctr("postgres"),
                "sh",
                "-ec",
                'exec psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "$1"',
                "sh",
                stmt,
            ]
        )

    def schema(self):
        return self.sql("SELECT version_num FROM alembic_version")

    def idle(self):
        return (
            self.sql(
                "SELECT NOT EXISTS(SELECT 1 FROM background_jobs WHERE status IN ('queued','processing','cancelling')) "
                "AND NOT EXISTS(SELECT 1 FROM imports WHERE status IN ('queued','processing','cancelling')) "
                "AND EXISTS(SELECT 1 FROM worker_runtime_states WHERE worker_key='primary' AND state='idle' "
                "AND heartbeat_at>now()-interval '100 seconds')"
            )
            == "t"
        )

    def protected(self):
        """Bound the hot rollback contract to the same PG instance and four named volumes."""
        keys = ("postgres", "api", "import-worker")
        snapshots = {}
        for node in self.nodes(keys):
            role = node["Config"]["Labels"]["com.docker.compose.service"]
            mounts = {m["Destination"]: m["Name"] for m in node["Mounts"] if m["Type"] == "volume"}
            snapshots[role] = mounts
        need(snapshots["api"] == snapshots["import-worker"] and set(snapshots["api"]) == DATA)
        return snapshots

    def image(self, role, r, ref=None):
        rev, i = self.role_image(role, r)
        need(i["config"] in i["engine_ids"] and re.fullmatch("sha256:[a-f0-9]{64}", i["config"]))
        actual = self.inspect(
            "image",
            ref or self.images(r)[dict(zip(ROLES, ("API_IMAGE", "WORKER_IMAGE", "WEB_IMAGE")))[role]],
        )
        labels = actual["Config"]["Labels"]
        need(
            actual["Id"] in i["engine_ids"]
            and actual["RootFS"]["Layers"] == i["rootfs"]
            and actual["Os"] == "linux"
            and actual["Architecture"] == "amd64"
            and labels["org.opencontainers.image.revision"] == rev
            and labels["org.opencontainers.image.source"] == "https://github.com/" + r["repository"]
        )
        return actual["Id"]

    def _fingerprint_runtime(self):
        cfg = json.loads(self.dc("config", "--format", "json"))
        services = cfg["services"]
        need(set(services) <= {"api", "web", "migrate", "import-worker", "postgres", "clamav"})
        env = services["api"]["environment"]
        for role in ("api", "migrate", "import-worker"):
            e = services[role]["environment"]
            need(
                e["ASSET_STORAGE_BACKEND"] == "local"
                and e["ATTACHMENT_SCANNER"] in ("disabled", "clamav")
                and urlsplit(e["DATABASE_URL"]).hostname == "postgres"
                and e["AUTH_ENABLED"].lower() == "true"
            )
        need(env["PUBLIC_WEB_BASE_URL"].rstrip("/") == self.origin)
        for role in ROLES + ("migrate",):
            s = services[role]
            s.pop("image")
            need(
                not s.get("privileged")
                and not s.get("devices")
                and not s.get("cap_add")
                and not s.get("volumes_from")
                and not s.get("network_mode")
                and not s.get("entrypoint")
            )
            if role in ("web", "api"):
                need(all(p.get("host_ip") == "127.0.0.1" for p in s.get("ports", [])))
            mounts = {m["target"]: m for m in s.get("volumes", [])}
            expected = (
                DATA
                if role == "import-worker"
                else DATA | {"/run/chat-reader-updater"}
                if role == "api"
                else set()
            )
            if PROFILE.is_file() and role in ROLES:
                expected = expected | {"/tmp"}
            need(set(mounts) == expected)
            for target, m in mounts.items():
                if target == "/tmp":
                    need(
                        m["type"] == "bind" and m["source"] == str(SCRATCH / role) and not m.get("read_only")
                    )
                elif target in DATA:
                    need(m["type"] == "volume")
                else:
                    need(m["type"] == "bind" and m["source"] == target and m.get("read_only"))
        need(
            not services["postgres"].get("ports")
            and len(services["postgres"]["volumes"]) == 1
            and services["postgres"]["volumes"][0]["type"] == "volume"
            and services["postgres"]["volumes"][0]["target"] == "/var/lib/postgresql/data"
        )
        h = hashlib.sha256(json.dumps(cfg, sort_keys=True).encode())
        roles = ROLES + ("postgres",)
        nodes = self.nodes(roles)
        names = sorted({m["Name"] for node in nodes for m in node["Mounts"] if m["Type"] == "volume"})
        for name in names:
            self.inspect("volume", name)
        for role, actual in zip(roles, nodes):
            spec = services[role]
            actual_env = dict(x.split("=", 1) for x in actual["Config"]["Env"])
            need(all(actual_env.get(k) == str(v) for k, v in spec.get("environment", {}).items()))
            if role == "api" and actual["State"]["Running"]:
                need(
                    int(self.run(["docker", "exec", actual["Id"], "id", "-u"]))
                    == json.loads(exact(ETC / "source.json").read_text())["command_uid"]
                )
            actual_mounts = {m["Destination"]: m for m in actual["Mounts"]}
            for m in spec.get("volumes", []):
                if m["type"] == "volume":
                    name = cfg["volumes"][m["source"]]["name"]
                    need(actual_mounts[m["target"]]["Name"] == name)
                    info = self.inspect("volume", name)
                    need(
                        info["Driver"] == "local"
                        and not info["Options"]
                        and info["Labels"]["com.docker.compose.project"] == self.project
                    )
                    h.update(name.encode())
        h.update(self.ctr("postgres").encode())
        return h

    def fingerprint(self):
        h = self._fingerprint_runtime()
        for p in self.config_paths():
            blob = exact(p).read_bytes()
            h.update(hashlib.sha256(blob).digest())
        return h.hexdigest()

    def live(self, r, expect_running=True, roles=ROLES):
        for role, x in zip(roles, self.nodes(roles)):
            label = x["Config"]["Labels"]
            need(
                label["com.docker.compose.project"] == self.project
                and label["com.docker.compose.service"] == role
            )
            need(not x["HostConfig"]["Privileged"] and not x["HostConfig"].get("CapAdd"))
            need(
                x["Image"] == self.image(role, r)
                and (expect_running is None or x["State"]["Running"] == expect_running)
                and (expect_running is None or not x["State"]["OOMKilled"])
            )
            wanted = (
                DATA
                if role == "import-worker"
                else DATA | {"/run/chat-reader-updater"}
                if role == "api"
                else set()
            )
            mounts = {m["Destination"]: m for m in x["Mounts"]}
            need(set(mounts) - ({"/tmp"} if PROFILE.is_file() else set()) == wanted)
            for dest, m in mounts.items():
                if dest == "/tmp":
                    need(
                        m["Type"] == "bind"
                        and m["Source"] == str(SCRATCH / role)
                        and m["RW"]
                        and m["Propagation"] == "rprivate"
                    )
                elif dest in DATA:
                    need(m["Type"] == "volume" and m["RW"])
                else:
                    need(m["Type"] == "bind" and m["Source"] == dest and not m["RW"])
            if role in ("api", "web"):
                need(
                    all(
                        p["HostIp"] == "127.0.0.1"
                        for ps in (x["HostConfig"].get("PortBindings") or {}).values()
                        for p in ps
                    )
                )
            base = self.inspect("image", x["Image"])["Config"]
            if PROFILE.is_file():
                need(self.stock_runtime(x["Config"], base))
            need(
                x["Config"].get("User") == base.get("User")
                and x["Config"].get("Entrypoint") == base.get("Entrypoint")
            )
            expected = (
                ["python", "-m", "app.workers.import_worker"] if role == "import-worker" else base["Cmd"]
            )
            need(x["Config"]["Cmd"] == expected)
            # The image label alone cannot detect `docker exec` edits in the
            # writable layer. Never bless a patched core as a stock installation.
            self.check_core(x)

    @staticmethod
    def stock_runtime(actual, base):
        # Read-only roots don't protect programs explicitly loaded from writable
        # data/scratch via an operator's custom loader or working directory.
        def loading(cfg):
            env = dict(s.split("=", 1) for s in cfg.get("Env", []))
            return {
                k: v
                for k, v in env.items()
                if k.startswith(("LD_", "DYLD_", "PYTHON", "UVICORN_", "GUNICORN_"))
                or k in ("PATH", "NODE_OPTIONS", "NODE_PATH", "BASH_ENV", "ENV", "TMPDIR", "TMP", "TEMP")
            }

        return actual.get("WorkingDir") == base.get("WorkingDir") and loading(actual) == loading(base)

    def check_core(self, node):
        if not PROFILE.is_file():
            return self.unpatched(node["Id"])
        hc = node["HostConfig"]
        need(
            hc["ReadonlyRootfs"]
            and not hc["Privileged"]
            and not hc.get("CapAdd")
            and not hc.get("Devices")
            and not hc.get("VolumesFrom")
            and hc.get("PidMode") in ("", None)
            and hc.get("IpcMode") in ("", None, "private")
            and "ALL" in (hc.get("CapDrop") or [])
            and any(x in ("no-new-privileges:true", "no-new-privileges") for x in hc.get("SecurityOpt") or [])
            and not hc.get("Tmpfs")
        )
        role = node["Config"]["Labels"]["com.docker.compose.service"]
        need(role in ROLES)
        mount = next((m for m in node["Mounts"] if m["Destination"] == "/tmp"), {})
        need(
            mount.get("Type") == "bind"
            and mount.get("Source") == str(SCRATCH / role)
            and mount.get("RW")
            and mount.get("Propagation") == "rprivate"
        )
        self.scratch_safe(role)
        need(all(m["Destination"] in DATA | {"/run/chat-reader-updater", "/tmp"} for m in node["Mounts"]))

    def scratch_safe(self, role):
        root = exact(SCRATCH, "dir").stat()
        sub = exact(SCRATCH / role, "dir").stat()
        need(
            root.st_uid == sub.st_uid == 0
            and root.st_mode & 0o777 == 0o700
            and sub.st_mode & 0o7777 == 0o1777
        )
        lines = [r.split() for r in Path("/proc/self/mountinfo").read_text().splitlines()]
        mounts = [r for r in lines if r[4] == str(SCRATCH)]
        need(
            len(mounts) == 1
            and {"noexec", "nosuid", "nodev", "rw"} <= set(mounts[0][5].split(","))
            and not any(r[4].startswith(str(SCRATCH) + "/") for r in lines)
        )

    def unpatched(self, cid):
        need(re.fullmatch("[a-f0-9]{64}", cid))
        for change in docker_read("containers/" + cid + "/changes") or []:
            dest = change["Path"]
            need(
                not any(
                    dest == p or dest.startswith(p + "/")
                    for p in ("/app", "/usr", "/etc", "/lib", "/bin", "/opt", "/sbin")
                )
            )

    def exclusive(self):
        """Reject unaccounted writers rather than claiming their files were frozen."""
        roles = {self.ctr(k) for k in ROLES + ("postgres",)}
        volumes = set()
        ips = set()
        running = [c["Id"] for c in docker_read("containers/json")]
        ctrs = [self.inspect("container", cid) for cid in set(running) | roles]
        for c in ctrs:
            if c["Id"] not in roles:
                continue
            volumes.update(m["Name"] for m in c["Mounts"] if m["Type"] == "volume")
            for net in c["NetworkSettings"]["Networks"].values():
                for key in ("IPAddress", "GlobalIPv6Address"):
                    if net.get(key):
                        ips.add(str(ipaddress.ip_address(net[key])))
        for c in ctrs:
            if c["Id"] in roles:
                continue
            need(not any(m.get("Name") in volumes and m["RW"] for m in c["Mounts"]))
        actual = self.sql(
            "SELECT DISTINCT host(client_addr) FROM pg_stat_activity WHERE datname=current_database() AND client_addr IS NOT NULL"
        )
        need(all(addr in ips for addr in actual.splitlines()))

    def pointertext(self, r):
        i = self.images(r)
        text = "RELEASE_SHA={}\nAPI_IMAGE={}\nWEB_IMAGE={}\n".format(
            r["revision"], i["API_IMAGE"], i["WEB_IMAGE"]
        )
        if i["WORKER_IMAGE"] != i["API_IMAGE"]:
            text += "WORKER_IMAGE=" + i["WORKER_IMAGE"] + "\n"
        return text

    def pointer_matches(self, r):
        pairs = dict(
            line.split("=", 1)
            for line in exact(self.pointer / "current-images.env").read_text().splitlines()
            if line and not line.startswith("#")
        )
        need(pairs == dict(line.split("=", 1) for line in self.pointertext(r).splitlines()))

    def probe(self, path, code, build=None, method="GET"):
        return all(self._probe_at(origin, path, code, build, method) for origin in self.origins)

    @staticmethod
    def _probe_at(origin, path, code, build, method):
        # No redirects: a login redirect is not a successful health verification.
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *_):
                return None

        try:
            # Identify the actual client to both ingress providers. In particular,
            # some providers reject Python's generic urllib agent before routing.
            req = urllib.request.Request(
                origin + path, method=method,
                headers={"Cache-Control": "no-cache, no-store", "User-Agent": PROBE_AGENT},
            )
            with urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect).open(req, timeout=6) as r:
                return r.status == code and (build is None or r.headers.get("X-Chat-Reader-Build") == build)
        except urllib.error.HTTPError as e:
            with e:
                return e.code == code and build is None
        except OSError:
            return False

    def gate_owned(self):
        return GATE.is_file() and GATE.read_text() == self.dir.name

    def config_paths(self, base_only=False):
        return (
            [
                self.compose,
                self.envfile,
                ETC / "host.json",
                ETC / "source.json",
                LIB / "api-socket.yml",
            ]
            + self.nginx
            + ([PROFILE, LIB / "program-profile.yml"] if PROFILE.is_file() and not base_only else [])
        )

    def file_seal(self, base_only=False):
        h = hashlib.sha256()
        for p in self.config_paths(base_only):
            h.update(hashlib.sha256(exact(p).read_bytes()).digest())
        return h.hexdigest()

    def running_receipt(self, r, externally_ready=()):
        roles = ROLES + ("postgres",)
        nodes = self.nodes(roles)
        result = []
        for role, n in zip(roles, nodes):
            s = n["State"]
            need(s["Running"] and not s["OOMKilled"] and not s["Restarting"])
            if role != "import-worker":
                status = s["Health"]["Status"]
                need(status == "healthy" or (role in externally_ready and status == "starting"))
            if role != "postgres":
                need(n["Image"] in self.role_image(role, r)[1]["engine_ids"])
            result.append([n["Id"], n["Image"], s["StartedAt"], n["RestartCount"]])
        return {"roles": result, "config": self.file_seal(), "schema": self.schema()}

    def writers(self):
        # Includes committed tuples/deletes on all business tables, even changes
        # which preserve row count. The worker's own heartbeat is the only exemption.
        return self.sql(
            "SELECT relid||':'||n_tup_ins||':'||n_tup_upd||':'||n_tup_del FROM pg_stat_user_tables "
            "WHERE schemaname='public' AND relname<>'worker_runtime_states' ORDER BY relid"
        )

    def fenced(self):
        need(self.gate_owned() and self.probe("/api/auth/session", 503)
             and self.probe("/api/imports/preview", 503) and self.probe("/__updates/status", 404))
        if len(self.origins) > 1:
            need(self.probe("/api/imports/preview", 503, method="POST") and
                 self.probe(APPEND_PROBE, 503, method="POST"))

    def reopen(self, release):
        try:
            if os.path.lexists(str(GATE)):
                need(self.gate_owned())
                GATE.unlink()
                fd = os.open(str(GATE.parent), os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            if len(self.origins) > 1:
                self.program_public(release)
            else:
                need(self.probe("/api/admin/runtime-status", 401) and self.probe("/login", 200))
        except Exception:
            if not os.path.lexists(str(GATE)):
                durable(GATE, self.dir.name, 0o640)
            raise

    def health(self, r):
        self.live(r)
        need(self.schema() == r["schema"])
        for role in ("postgres", "web", "api"):
            poll(lambda: self.inspect("container", self.ctr(role))["State"]["Health"]["Status"] == "healthy")
        since = self.inspect("container", self.ctr("import-worker"))["State"]["StartedAt"]
        need(re.fullmatch(r"[0-9TZ.:\-]+", since))
        poll(
            lambda: (
                self.sql(
                    "SELECT EXISTS(SELECT 1 FROM worker_runtime_states WHERE worker_key='primary' AND "
                    "heartbeat_at >= '{}'::timestamptz AND heartbeat_at>now()-interval '90 seconds')".format(
                        since
                    )
                )
                == "t"
            )
        )
        if not (self.probe("/api/health", 200) and self.probe("/__updates/status", 404)):
            raise PublicProbeFailed()
        if len(self.origins) > 1:
            rev, _ = self.role_image("api", r)
            if not self.probe("/api/health", 200, sha(("reader:api:" + rev).encode())):
                raise PublicProbeFailed()
        need(
            self.run(
                [
                    "docker",
                    "exec",
                    self.ctr("api"),
                    "python",
                    "-c",
                    "import urllib.request,urllib.error\ntry: urllib.request.urlopen('http://127.0.0.1:8000/api/admin/runtime-status')\nexcept urllib.error.HTTPError as e: print(e.code)",
                ]
            )
            == "401"
        )

    def up(self, r):
        self.dc(
            "up",
            "--no-start",
            "--no-deps",
            "--no-build",
            "--pull",
            "never",
            *ROLES,
            env=self.images(r),
        )
        self.refs.clear()
        self.run(["docker", "start"] + [self.ctr(k) for k in ROLES])

    def stopped(self):
        need(all(not x["State"]["Running"] for x in self.nodes(ROLES)))

    def migration_command(self, release):
        schema = release["schema"]
        need(re.fullmatch(r"[0-9]{8}_[0-9]{4}", schema))
        images = self.images(release)
        service = json.loads(self.dc("config", "--format", "json", env=images))["services"]["migrate"]
        need(service["image"] == images["API_IMAGE"] and service.get("pull_policy") in (None, "missing", "if_not_present", "never"))
        help_text = self.dc("run", "--help")
        for flag in ("--no-deps", "--entrypoint", "--rm", "-T"):
            need(re.search(r"(?m)^\s*" + re.escape(flag) + r"(?=[\s,=]|$)", help_text))
        if re.search(r"(?m)^\s*--pull(?=[\s=]|$)", help_text):
            pull = ["--pull", "never"]
        else:
            # Compose 2.27 honors the service policy but has no `run --pull`.
            # A legacy host must exclude both registry access and source builds.
            need(service.get("pull_policy") == "never" and "build" not in service)
            pull = []
        return ["run", "--rm", "--no-deps"] + pull + [
            "-T", "--entrypoint", "alembic", "migrate", "upgrade", schema,
        ]

    def admission_for_restart(self):
        f = self.dir
        old = self.old
        if self.new["schema"] != old["schema"]:
            self.migration_command(self.new)
        for role in ROLES:
            self.image(role, self.new)
        if not (f / "staging-job").exists():
            self.do("admit")
            return
        stage = exact(f / "staging-job").read_text()
        need(re.fullmatch("[0-9a-f]{32}", stage))
        prior = json.loads(exact(JOBS / stage / "incumbent").read_text())
        # Config/HostConfig and mounts are immutable for an existing container.
        # Check all mutable inputs again, including its writable layer.
        need(not GATE.exists() and self.running_receipt(old) == prior and prior["schema"] == old["schema"])
        self.pointer_matches(old)
        self.exclusive()
        for role, record in zip(ROLES, prior["roles"]):
            need(self.image(role, old) == record[1])
            self.check_core(self.inspect("container", record[0]))
        if not (self.probe("/api/health", 200) and self.probe("/api/admin/runtime-status", 401)):
            raise PublicProbeFailed()
        durable(f / "incumbent", json.dumps(prior, sort_keys=True))

    def recovery_stamp(self, verify=False):
        # Only root installs this proof, after an isolated physical restore.
        need(self.backups is not None)
        receipt = exact(ETC / "program-recovery.json")

        def trusted(p):
            s = p.lstat()
            need(s.st_uid == 0 and not s.st_mode & 0o022)
            return [s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns]

        trusted(receipt)
        need(receipt.stat().st_size < 4096)
        proof = json.loads(receipt.read_text())
        relative = proof["backup"]
        need(re.fullmatch(r"(?:update-[0-9a-f]{32}/)?chat-reader-[0-9]{8}T[0-9]{6}Z", relative))
        directory = exact(self.backups / relative, "dir")
        for parent in (self.backups, directory.parent, directory):
            trusted(parent)
        members = {
            "MANIFEST",
            "SHA256SUMS",
            "postgres.dump",
            "postgres.toc",
            "imports.tar.gz",
            "exports.tar.gz",
            "offline.tar.gz",
            "assets.tar.gz",
        }
        need({p.name for p in directory.iterdir()} == members)
        seals = {n: trusted(exact(directory / n)) for n in members}
        need(
            proof["format"] == 1
            and proof["repository_id"] == self.old["repository_id"]
            and proof["repository"] == self.old["repository"]
            and proof["schema"] == self.old["schema"]
            and proof["restored"] == ["postgres", "imports", "exports", "offline", "assets"]
        )
        for n, key in (("MANIFEST", "manifest_sha256"), ("SHA256SUMS", "sums_sha256")):
            p = directory / n
            need(p.stat().st_size <= 16384 and hashlib.sha256(p.read_bytes()).hexdigest() == proof[key])
        stamp = directory.name[len("chat-reader-") :]
        stamp_iso = datetime.datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").strftime("%Y-%m-%dT%H:%M:%SZ")
        need("created_at=" + stamp in (directory / "MANIFEST").read_text().splitlines())
        result = {
            "files": seals,
            "proof": hashlib.sha256(receipt.read_bytes()).hexdigest(),
            "at": stamp_iso,
        }
        if verify:
            self.run(
                ["sh", LIB / "verify_backup.sh", directory],
                env={"POSTGRES_IMAGE": self.inspect("container", self.ctr("postgres"))["Image"]},
                quiet=True,
                timeout=7200,
            )
            need(self.recovery_stamp() == result)
        return result

    def register_recovery(self):
        checked = self.recovery_stamp(verify=True)
        durable(
            JOBS.parent / "program-recovery-seal.json",
            json.dumps({"at": int(time.time()), "stamp": checked}, sort_keys=True),
        )

    def known_recovery(self):
        # The root-owned seal follows a full physical restore and independent
        # local read. Refuse on replacement, metadata change or stale scrub.
        # Never reread several GiB merely because someone opened the panel.
        p = exact(JOBS.parent / "program-recovery-seal.json")
        st = p.stat()
        need(st.st_uid == 0 and not st.st_mode & 0o077 and st.st_size < 16384)
        record = json.loads(p.read_text())
        need(0 <= int(time.time()) - record["at"] <= 7 * 86400)
        actual = self.recovery_stamp()
        need(actual == record["stamp"])
        return actual

    def release_layers(self, release, *, allow_missing):
        # docker load assigns all four tags, including aliases that Compose
        # normally resolves through API_IMAGE. An occupied tag must match.
        layers = []
        for tag in (*ROLES, "migrate"):
            role = "web" if tag == "web" else "api"
            ref = "chat-reader-" + tag + ":" + release["revision"]
            try:
                self.image(role, release, ref)
            except ImageAbsent:
                if allow_missing:
                    continue
                raise
            layers.append(release["images"][role]["rootfs"])
        return layers

    def program_budget(self, load_bytes=0, download_bytes=0):
        # Account per actual filesystem. No new DB/volume archive is created.
        journal = self.dir
        docker = exact(docker_read("info")["DockerRootDir"], "dir")
        budget = {}
        for path, amount in (
            (journal, (128 << 20) + download_bytes),
            (docker, (512 << 20) + load_bytes),
        ):
            dev = path.stat().st_dev
            budget[dev] = budget.get(dev, 0) + amount
        for path in (journal, docker):
            if shutil.disk_usage(str(path)).free < budget[path.stat().st_dev]:
                raise InsufficientSpace()

    def program_public(self, target):
        for role, path in (("web", "/login"), ("api", "/api/health")):
            rev, _ = self.role_image(role, target)
            marker = hashlib.sha256(("reader:" + role + ":" + rev).encode()).hexdigest()
            if not self.probe(path, 200, marker):
                raise PublicProbeFailed()
        if not (self.probe("/api/admin/runtime-status", 401) and self.probe("/__updates/status", 404)):
            raise PublicProbeFailed()

    def program_ready(self, target, changed):
        # The image healthcheck runs on a timer. An actual HTTPS response from
        # this exact build is better than waiting for its first scheduled tick.
        def ready():
            try:
                self.program_public(target)
                return True
            except PublicProbeFailed:
                return False

        self.live(target)
        poll(ready, 60, PublicProbeFailed)
        receipt = self.running_receipt(target, changed)
        need(receipt["schema"] == target["schema"])
        started = receipt["roles"][ROLES.index("import-worker")][2]
        need(re.fullmatch(r"[0-9TZ.:\-]+", started))
        need(
            self.sql(
                "SELECT EXISTS(SELECT 1 FROM worker_runtime_states WHERE worker_key='primary' AND "
                "heartbeat_at >= '{}'::timestamptz AND heartbeat_at>now()-interval '90 seconds')".format(
                    started
                )
            )
            == "t"
        )
        return receipt

    def program_pointer_pair(self):
        return {
            "job": self.dir.name,
            "from": sha(self.pointertext(self.old).encode()),
            "to": sha(self.pointertext(self.new).encode()),
        }

    def program_pointer_record(self):
        rollback = self.pointer / "rollback-images.env"
        prior = sha(exact(rollback).read_bytes()) if os.path.lexists(rollback) else None
        return dict(self.program_pointer_pair(), prior=prior)

    def finish_program_pointers(self):
        # A crash between the two renames leaves the new program active.
        # Complete only this job's exact recorded transition. In particular,
        # never replace a rollback pointer changed by a different deployment.
        self.pointer_matches(self.new)
        rollback = self.pointer / "rollback-images.env"
        expected = self.pointertext(self.old)
        intent = distinct_json(exact(self.dir / "program-pointers").read_text())
        if os.path.lexists(rollback) and exact(rollback).read_bytes() == expected.encode():
            # Both writes landed. The prior rollback bytes are gone, but the
            # completed pair alone cannot identify the job that committed it.
            need(isinstance(intent, dict) and "prior" in intent)
            prior = intent.pop("prior")
            need(prior is None or (isinstance(prior, str) and re.fullmatch("[0-9a-f]{64}", prior)))
            need(intent == self.program_pointer_pair())
            return
        need(intent == self.program_pointer_record())
        durable(rollback, expected)
        need(exact(rollback).read_bytes() == expected.encode())

    def program_op(self, op):
        j = json.loads(exact(self.dir / "program.json").read_text())
        roles = j["Plan"]["roles"]
        need(roles in (["api"], ["web"], ["api", "web"]) and PROFILE.is_file() and not GATE.exists())
        stage = exact(self.dir / "staging-job").read_text()
        need(id_valid(stage) and stage == j["Stage"])
        source = exact(JOBS / stage, "dir")
        plan = json.loads(exact(source / "plan.json").read_text())
        incumbent = json.loads(exact(source / "incumbent").read_text())
        need(
            plan == j["Plan"] and plan["mode"] == "program"
            and all(self.old[k] == self.new[k] for k in ("schema", "provider_abi", "job_abi"))
        )
        if op == "program-preflight":
            self.pointer_matches(self.old)
            # This signed pair changes application images only: schema and
            # storage ABIs are fixed above, and data volumes stay mounted.
            # Image rollback keeps current data, so it must not depend on an
            # optional disaster-recovery backup being configured.
            self.program_budget()
            need(self.fingerprint() == self.fp)
            self.exclusive()
            baseline = self.program_ready(self.old, roles)
            if not j["Rollback"]:
                need(baseline == incumbent)
            for r in (self.old, self.new):
                for k in ROLES:
                    self.image(k, r)
            for k in set(ROLES) - set(roles):
                need(self.role_image(k, self.old) == self.role_image(k, self.new))
            durable(
                self.dir / "program-baseline",
                json.dumps({"live": baseline, "mounts": self.protected()}),
            )
            return
        receipt = json.loads(exact(self.dir / "program-baseline").read_text())
        before_roles = receipt["live"]["roles"]
        need(
            isinstance(before_roles, list)
            and len(before_roles) == len(ROLES) + 1
            and all(isinstance(row, list) and len(row) == 4 for row in before_roles)
            and receipt["live"]["schema"] == self.old["schema"]
            and receipt["live"]["config"] == self.file_seal()
            and self.schema() == self.old["schema"]
            and self.protected() == receipt["mounts"]
        )
        for k, before in zip(ROLES + ("postgres",), before_roles):
            if k not in roles:
                n = self.inspect("container", self.ctr(k))
                need(
                    [n["Id"], n["Image"], n["State"]["StartedAt"], n["RestartCount"]] == before
                    and n["State"]["Running"]
                )
        if op != "program-committed":
            self.pointer_matches(self.old)
        if op in ("program-switch", "program-restore"):
            target = self.old if op == "program-restore" else self.new
            if op == "program-switch":
                need(self.running_receipt(self.old, roles) == receipt["live"])
            # Do not overwrite a third image or a foreign container after a crash.
            replace = []
            for k in roles:
                x = self.inspect("container", self.ctr(k))
                candidate = self.old if x["Image"] == self.image(k, self.old) else self.new
                # Even on recovery, never replace an unrelated mount, command,
                # privileged container or program that merely uses the same tag.
                self.live(candidate, None, (k,))
                state = x["State"]
                if (
                    op == "program-switch" or candidate is not self.old
                    or not state["Running"] or state["OOMKilled"] or state["Restarting"]
                    or state["Health"]["Status"] not in ("healthy", "starting")
                ):
                    replace.append(k)
            if op == "program-restore":
                need(self.fingerprint() == self.fp)
                marker = self.dir / "program-mutating"
                try:
                    info = marker.lstat()
                except FileNotFoundError:
                    started = False
                else:
                    need(stat.S_ISREG(info.st_mode) and exact(marker).read_bytes() == b"1")
                    started = True
                # The marker is durable before the first stop. Compare the full
                # running receipt under the adapter lock, including start times.
                if not replace:
                    current = self.program_ready(self.old, roles)
                    self.pointer_matches(self.old)
                    need(self.fingerprint() == self.fp and self.protected() == receipt["mounts"])
                    if current == receipt["live"]:
                        return "unchanged"
                    need(
                        started and current and current["config"] == receipt["live"]["config"]
                        and current["schema"] == self.old["schema"] and current["roles"] != before_roles
                        and len(current["roles"]) == len(before_roles)
                        and all(current["roles"][i] == before_roles[i]
                                for i, role in enumerate(ROLES + ("postgres",)) if role not in roles)
                    )
                    return "restored"
                # Without a valid marker this job may not restart any role.
                need(started)
            else:
                # Free space can change during preflight probes. Recheck before
                # the first mutation, never while recovering a stopped role.
                self.program_budget()
                durable(self.dir / "program-mutating", "1")
            # Do not let Compose's default timeout SIGKILL a live upload or transaction.
            # No timeout on the Docker daemon's stop operation; no worker drain/fence.
            self.run(
                ["docker", "stop", "-t", "-1"] + [self.ctr(k) for k in replace],
                timeout=6900,
            )
            self.dc(
                "up",
                "-d",
                "--no-deps",
                "--no-build",
                "--pull",
                "never",
                *replace,
                env=self.images(target),
            )
            self.refs.clear()
            if op == "program-restore":
                self.program_ready(target, roles)
                return "restored"
            return
        if op in ("program-health", "program-committed"):
            if op == "program-committed":
                self.pointer_matches(self.new)
            health = self.program_ready(self.new, roles)
            need(self.fingerprint() == self.fp)
            if op == "program-committed":
                self.finish_program_pointers()
            durable(self.dir / "program-healthy", json.dumps(health))
        elif op == "program-commit":
            need(
                self.running_receipt(self.new, roles)
                == json.loads(exact(self.dir / "program-healthy").read_text())
            )
            self.program_public(self.new)
            need(self.fingerprint() == self.fp)
            self.pointer_matches(self.old)
            intent = self.dir / "program-pointers"
            need(not os.path.lexists(intent))
            durable(intent, json.dumps(self.program_pointer_record()))
            durable(self.pointer / "current-images.env", self.pointertext(self.new))
            self.finish_program_pointers()
        else:
            raise ValueError("unknown program operation")

    # Configuration operations are local protocol messages from the coordinator,
    # not HTTP intents. It verifies Ed25519; the adapter binds that exact payload
    # to the local source, image IDs, Docker Env, gateway and immutable job IDs.
    def config_manifest(self, name, release):
        raw = gateway_module().read_file(ETC / ("configuration-" + name + ".json"))
        need(not release.get("installed_roles"))
        need(distinct_json(raw) == {k: v for k, v in release.items() if k != "transition"})
        return sha(raw)

    def resolved(self, release, content=None):
        return distinct_json(self.dc("config", "--format", "json", env=self.images(release), input_bytes=content))

    def exact_env(self, release, cfg):
        services = cfg["services"]
        tags = self.images(release)
        need(services["migrate"]["image"] == tags["API_IMAGE"])
        for role, node in zip(ROLES + ("postgres",), self.nodes(ROLES + ("postgres",))):
            if role != "postgres":
                key = dict(zip(ROLES, ("API_IMAGE", "WORKER_IMAGE", "WEB_IMAGE")))[role]
                need(services[role]["image"] == tags[key] and node["Image"] == self.image(role, release))
            # Postgres isn't an application release image. Its exact incumbent
            # container and four-volume layout are independently bound by the FP.
            base = self.inspect("image", node["Image"])
            need(base["Id"] == node["Image"])
            expected = environment(base["Config"].get("Env") or [])
            overrides = services[role].get("environment", {})
            need(ALIAS not in expected and isinstance(overrides, dict)
                 and all(isinstance(v, str) for v in overrides.values()))
            expected.update(overrides)
            need(environment(node["Config"]["Env"]) == expected)

    def gateway_op(self, op):
        need(not PROFILE.is_file() and not GATE.exists() and self.dir is None and self.old == self.new)
        self.config_manifest("current", self.old)
        mod = gateway_module()
        gateway = mod.Gateway(self, ETC, LIB)
        rotating = op in ("gateway-rotate-audit", "gateway-rotate-accept")
        need(not self.gateway_resume or op == "gateway-rotate-accept")
        if rotating:
            need("ingress_binding" in self.cfg and isinstance(self.gateway_expected, dict))
            if op == "gateway-rotate-accept":
                mod.proof_shape(self.gateway_expected)
                mod.proof_shape(self.gateway_previous)
            proof = (
                gateway.audit_rotation(self.gateway_expected)
                if op == "gateway-rotate-audit"
                else self.gateway_expected
            )
            self.origins = (self.origin, proof["alias"])
        elif "ingress_binding" not in self.cfg:
            proof = gateway.audit()  # Validates the root approval before ANY alias probe.
        else:
            # The only admitted retry is the exact already-written post-state.
            proof = self.gateway_expected
            need(op == "gateway-accept" and sha(mod.read_file(ETC / "host.json")) == proof["after_host"]
                 and self.cfg["ingress_binding"]["approval_sha256"] == proof["approval"]
                 and self.origins == (self.origin, proof["alias"]))
        if op == "gateway-accept":
            need(proof == self.gateway_expected)
        self.origins = (self.origin, proof["alias"])
        self.pointer_matches(self.old)
        self.exclusive()
        self.protected()
        self.exact_env(self.old, self.resolved(self.old))
        self.health(self.old)
        self.program_public(self.old)
        if op == "gateway-rotate-accept":
            need(
                gateway.accept_rotation(
                    proof, self.gateway_previous, resume=self.gateway_resume
                )
                == proof
            )
        elif op == "gateway-accept":
            need(gateway.accept(proof) == proof)
        return json.dumps(proof)

    def checked_plan(self, op):
        need(not PROFILE.is_file())
        p = self.configuration
        auth_keys = "version alias from_alias current_manifest_sha256 target_manifest_sha256 prepare_id apply_id expires".split()
        legacy_auth_keys = set(auth_keys) - {"from_alias"}
        keys = set(auth_keys + "from target before_fp source_sha256".split())
        need(isinstance(p, dict) and set(p) == (keys if op == "alias-plan" else keys | {"layout"}))
        mod = gateway_module()
        auth = ETC / "alias-authorization.json"
        approved = distinct_json(mod.read_file(auth, private=True, limit=16384))
        expected_auth = {k: p[k] for k in auth_keys}
        need(
             stat.S_IMODE(auth.lstat().st_mode) == 0o600
             and (
                 approved == expected_auth
                 or (not p["from_alias"] and set(approved) == legacy_auth_keys
                     and approved == {k: p[k] for k in legacy_auth_keys})
             )
             and type(p["version"]) is int and p["version"] == 1
             and type(p["expires"]) is int and 0 < p["expires"] - int(time.time()) <= 86400
             and id_valid(p["prepare_id"]) and id_valid(p["apply_id"]) and p["prepare_id"] != p["apply_id"])
        if p["from_alias"]:
            mod.dns_origin(p["from_alias"])
            need(p["from_alias"] != p["alias"])
        need(self.origins == (self.origin, p["alias"]) and self.cfg["ingress_binding"]["alias"] == p["alias"]
             and re.fullmatch(r"[a-f0-9]{64}", self.fp) and p["before_fp"] == self.fp)
        source = mod.read_file(ETC / "source.json")
        need(sha(source) == p["source_sha256"])
        for k in ("repository", "repository_id"):
            need(distinct_json(source)[k] == self.old[k] == self.new[k])
        need(p["from"] == self.old["archive_sha256"] != self.new["archive_sha256"] == p["target"]
             and self.old["revision"] != self.new["revision"]
             and all(self.old[k] == self.new[k] for k in ("schema", "provider_abi", "job_abi"))
             and self.config_manifest("current", self.old) == p["current_manifest_sha256"]
             and self.config_manifest("target", self.new) == p["target_manifest_sha256"])
        if op == "alias-plan":
            need(self.dir is None)
        else:
            need(set(p["layout"]) == {"before_compose", "after_compose", "before_seal", "after_seal"}
                 and all(re.fullmatch(r"[a-f0-9]{64}", v) for v in p["layout"].values()))
            need(self.dir.name == p["prepare_id" if op == "alias-stage" else "apply_id"])
        return p

    def preview_alias(self, before, alias, previous_alias=""):
        mod = gateway_module()
        after = alias_compose(before, alias, previous_alias)
        # Unset locally, not even a second empty/interpolated source for this key.
        need(ALIAS.encode() not in mod.read_file(self.envfile))
        hashes = {}
        configs = []
        for label, release in (("old", self.old), ("target", self.new)):
            old, new = self.resolved(release, before), self.resolved(release, after)
            check_delta(old, new, alias, previous_alias)
            need(self.resolved(release) == old)
            tags = self.images(release)
            for role, key in (("api", "API_IMAGE"), ("migrate", "API_IMAGE"),
                              ("import-worker", "WORKER_IMAGE"), ("web", "WEB_IMAGE")):
                need(old["services"][role]["image"] == tags[key])
                old["services"][role].pop("image")
            configs.append(old)
            hashes[label] = sha(json.dumps(new, sort_keys=True).encode())
        need(configs[0] == configs[1])  # varying the candidate may select images, not additional config
        before_h, after_h = hashlib.sha256(), hashlib.sha256()
        paths = self.config_paths()
        need(len(set(paths)) == len(paths) and paths[0] == self.compose)
        for path in paths:
            data = mod.read_file(path)
            if path == self.compose:
                need(before == data)
            before_h.update(hashlib.sha256(data).digest())
            after_h.update(hashlib.sha256(after if path == self.compose else data).digest())
        layout = dict(before_compose=sha(before), after_compose=sha(after),
                      before_seal=before_h.hexdigest(), after_seal=after_h.hexdigest())
        return layout, hashes

    def alias_old(self):
        self.pointer_matches(self.old)
        self.exclusive()
        self.exact_env(self.old, self.resolved(self.old))
        need(self.schema() == self.old["schema"] and self.fingerprint() == self.fp)

    def registered_gateway(self):
        proof = self.gateway_expected
        need(isinstance(proof, dict) and proof["alias"] == self.origins[1])
        gateway_module().Gateway(self, ETC, LIB).verify_accepted(proof)

    def alias_prepare(self, op, p):
        need(not GATE.exists())
        self.alias_old()
        self.registered_gateway()
        before = gateway_module().read_file(self.compose)
        layout, hashes = self.preview_alias(before, p["alias"], p["from_alias"])
        if op == "alias-plan":
            self.live(self.old)
            self.program_public(self.old)
            return json.dumps(layout)
        need(layout == p["layout"])
        receipt = distinct_json(exact(self.dir / "incumbent").read_bytes())
        need(receipt == self.running_receipt(self.old) and receipt["config"] == layout["before_seal"])
        stage = self.dir / "alias-stage"
        need(not stage.exists() and not (self.dir / "alias-before.compose").exists())
        durable(self.dir / "alias-before.compose", before)
        durable(stage, json.dumps(dict(plan=p, views=hashes, incumbent=receipt, mounts=self.protected())))

    def alias_context(self, p):
        mod = gateway_module()
        stage = JOBS / p["prepare_id"]
        need(exact(self.dir / "staging-job").read_text() == stage.name and
             distinct_json(mod.read_file(stage / "plan.json", private=True))["mode"] == "full")
        staged = distinct_json(mod.read_file(stage / "alias-stage", private=True))
        before = mod.read_file(stage / "alias-before.compose", private=True)
        need(staged["plan"] == p and sha(before) == p["layout"]["before_compose"]
             and staged["incumbent"] == distinct_json(mod.read_file(stage / "incumbent", private=True)))
        return staged, before

    def alias_backup(self, p, staged, before):
        # The original backup op is the ONLY producer/verifier of the five data
        # members. Attach confidential configuration material beside (never IN)
        # its immutable set, so it survives even if the job journal is archived.
        need(self.backups is not None)
        mod = gateway_module()
        receipt = distinct_json(mod.read_file(self.dir / "backup" / "receipt", private=True))
        need(re.fullmatch(r"chat-reader-[0-9]{8}T[0-9]{6}Z", receipt["directory"])
             and receipt["mounts"] == staged["mounts"] == self.protected())
        sub = self.backups / ("update-" + self.dir.name)
        data = sub / receipt["directory"]
        manifest = mod.read_file(data / "MANIFEST", limit=16384)
        sums = mod.read_file(data / "SHA256SUMS", limit=16384)
        need(sha(manifest) == receipt["manifest"] and manifest.endswith(sums)
             and ("source_sha=" + self.old["revision"]).encode() in manifest.splitlines())
        components = {"postgres.dump", "imports.tar.gz", "exports.tar.gz", "assets.tar.gz", "offline.tar.gz"}
        lines = sums.decode("ascii").splitlines()
        names = [need(re.fullmatch(r"[a-f0-9]{64}  ([a-z.]+)", line)).group(1) for line in lines]
        need(len(names) == len(components) and set(names) == components and
             {x.name for x in data.iterdir()} == components | {"MANIFEST", "SHA256SUMS", "postgres.toc"})
        files = {}
        for name in sorted(components | {"postgres.toc"}):
            s = exact(data / name).lstat()
            need(s.st_uid == 0 and not s.st_mode & 0o022 and s.st_nlink == 1 and s.st_size > 0)
            files[name] = [s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns]
        info = dict(plan=p, data=receipt, sums=sha(sums), members=files, incumbent=staged["incumbent"],
                    mounts=staged["mounts"], paths=[])
        bundle = sub / "configuration-recovery"
        bundle.mkdir(mode=0o700)
        binding = self.cfg["ingress_binding"]
        if binding["version"] == 1:
            accepted_approval = ETC / "gateway-approval.json"
        else:
            accepted_approval = Path(binding["approval_file"])
        paths = self.config_paths() + [
            ETC / "gateway-before-host.json",
            ETC / "gateway-before.conf",
            ETC / "alias-authorization.json",
            ETC / "configuration-current.json",
            ETC / "configuration-current.json.sig",
            ETC / "configuration-target.json",
            ETC / "configuration-target.json.sig",
            accepted_approval,
        ]
        if type(binding["version"]) is int and binding["version"] == 2:
            paths.extend(
                (
                    ETC / ("gateway-rotation-" + binding["approval_sha256"] + "-before-host.json"),
                    ETC / ("gateway-rotation-" + binding["approval_sha256"] + "-before.conf"),
                )
            )
        # After a secondary-origin rotation, keep the exact A→B approval and
        # its preimage beside the data backup too. These files are optional on
        # the first admitted configuration cutover, but immutable once present.
        for name in ("gateway-approval.json", "gateway-rotation-approval.json"):
            path = ETC / name
            if path.is_file():
                paths.append(path)
        paths = list(dict.fromkeys(paths))
        paths += [self.pointer / "current-images.env"]
        previous = self.pointer / "rollback-images.env"
        info["had_rollback_pointer"] = os.path.lexists(str(previous))
        if info["had_rollback_pointer"]:
            paths.append(previous)
        for i, path in enumerate(paths):
            blob = mod.read_file(path)
            need(path != self.compose or blob == before)
            dst = bundle / ("%03d" % i)
            durable(dst, blob)
            need(mod.read_file(dst, private=True) == blob)
            info["paths"].append([str(path), dst.name, sha(blob)])
        raw = json.dumps(info, sort_keys=True).encode()
        durable(bundle / "receipt", raw)
        need(mod.read_file(bundle / "receipt", private=True) == raw)
        # Persist the new subdirectory entries, not just the receipt's inode.
        for directory in (sub, self.backups, self.dir, JOBS):
            fd = os.open(str(directory), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        return sha(raw)

    def verified_config_backup(self, plan):
        need(self.backups is not None)
        mod = gateway_module()
        sub = self.backups / ("update-" + self.dir.name)
        bundle = sub / "configuration-recovery"
        raw = mod.read_file(bundle / "receipt", private=True)
        need(sha(raw) == exact(self.dir / "alias-configured").read_text() == exact(self.dir / "alias-intent").read_text())
        info = distinct_json(raw)
        need(info["plan"] == plan and info["data"] == distinct_json(mod.read_file(self.dir / "backup" / "receipt", private=True)))
        data = sub / info["data"]["directory"]
        need(sha(mod.read_file(data / "MANIFEST")) == info["data"]["manifest"] and
             sha(mod.read_file(data / "SHA256SUMS")) == info["sums"])
        for name, identity in info["members"].items():
            s = exact(data / name).lstat()
            need([s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns] == identity)
        pointers = {}
        for name, member, checksum in info["paths"]:
            need(re.fullmatch(r"[0-9]{3}", member))
            blob = mod.read_file(bundle / member, private=True)
            need(sha(blob) == checksum)
            if Path(name).parent == self.pointer:
                pointers[Path(name).name] = blob
        need("current-images.env" in pointers and ("rollback-images.env" in pointers) == info["had_rollback_pointer"])
        return pointers

    def config_commit_pointers(self, plan):
        # A failed write leaves the known pair fenced. Never overwrite a
        # pre-existing rollback pointer that changed outside this transaction.
        before = self.verified_config_backup(plan)
        mod = gateway_module()
        for name in ("current-images.env", "rollback-images.env"):
            path = self.pointer / name
            actual = mod.read_file(path) if os.path.lexists(str(path)) else None
            need(actual == before.get(name))
        self.commit_pointers()
        need(mod.read_file(self.pointer / "rollback-images.env") == self.pointertext(self.old).encode() and
             mod.read_file(self.pointer / "current-images.env") == self.pointertext(self.new).encode())

    def alias_op(self, op):
        p = self.checked_plan(op)
        if op in ("alias-plan", "alias-stage"):
            return self.alias_prepare(op, p)
        staged, before = self.alias_context(p)
        inc, layout, f = staged["incumbent"], p["layout"], self.dir
        after = alias_compose(before, p["alias"], p["from_alias"])
        need(sha(after) == layout["after_compose"] and self.ctr("postgres") == inc["roles"][-1][0])
        if op == "alias-preflight":
            need(not GATE.exists() and not (f / "alias-preflight").exists())
            self.alias_old()
            need(self.running_receipt(self.old) == inc and self.protected() == staged["mounts"] and
                 self.preview_alias(before, p["alias"], p["from_alias"]) == (layout, staged["views"]))
            durable(f / "alias-preflight", p["target"])
            return
        need(exact(f / "alias-preflight").read_text() == p["target"] and
             distinct_json(exact(f / "incumbent").read_bytes()) == inc and
             self.protected() == staged["mounts"] and self.schema() == self.new["schema"] and
             not (f / "schema-attempted").exists())
        self.fenced()
        if op == "alias-configure":
            self.stopped()
            self.live(self.old, False)
            self.alias_old()
            need([self.ctr(k) for k in ROLES + ("postgres",)] == [r[0] for r in inc["roles"]] and
                 not (f / "candidate-started").exists() and not (f / "alias-intent").exists() and
                 self.preview_alias(before, p["alias"], p["from_alias"]) == (layout, staged["views"]))
            self.registered_gateway()
            recovery = self.alias_backup(p, staged, before)
            durable(f / "alias-intent", recovery)  # point of no automatic rollback, BEFORE replacing
            need(self.file_seal() == layout["before_seal"])
            gateway_module().replace_host(self.compose, before, after)
            need(self.file_seal() == layout["after_seal"])
            durable(f / "alias-configured", recovery)
            return
        recovery = gateway_module().read_file(self.backups / ("update-" + f.name) / "configuration-recovery" /
                                              "receipt", private=True)
        need(sha(recovery) == exact(f / "alias-intent").read_text() == exact(f / "alias-configured").read_text()
             and self.file_seal() == layout["after_seal"] and self.compose.read_bytes() == after
             and sha(json.dumps(self.resolved(self.new), sort_keys=True).encode()) == staged["views"]["target"])
        if op == "alias-switching":
            need(not (f / "candidate-started").exists())
            self.exclusive()
            self.live(self.old, False)
            self.exact_env(self.old, self.resolved(self.old, before))
            self.switch(inc, layout["after_seal"])
        elif op in ("alias-health", "alias-commit", "alias-confirm-pointers"):
            need(exact(f / "candidate-started").read_text() == self.new["revision"])
            self.exact_env(self.new, self.resolved(self.new))
            self.exclusive()
            observed = self.fingerprint()  # only real files and running containers, never a projected FP
            need(observed != self.fp and self.file_seal() == layout["after_seal"])
            if op == "alias-health":
                self.health(self.new)
                self.origin_contract()
                need(self.writers() == exact(f / "writers").read_text() and self.fingerprint() == observed)
                durable(f / "health-receipt", json.dumps(self.running_receipt(self.new), sort_keys=True))
                durable(f / "alias-health-fp", observed)
            else:
                need(observed == exact(f / "alias-health-fp").read_text())
                if op == "alias-confirm-pointers":
                    self.verified_config_backup(p)
                    self.health(self.new)
                    need(self.running_receipt(self.new) == distinct_json(exact(f / "health-receipt").read_bytes()) and
                         self.writers() == exact(f / "writers").read_text() and
                         self.fingerprint() == observed and self.gate_owned())
                    for name, release in (("current-images.env", self.new), ("rollback-images.env", self.old)):
                        need(gateway_module().read_file(self.pointer / name) == self.pointertext(release).encode())
                else:
                    self.config_commit_pointers(p)
                return observed
        else:
            raise ValueError("unknown configuration operation")

    def switch(self, incumbent, seal):
        self.stopped()
        need(self.gate_owned() and self.file_seal() == seal and
             [self.ctr(k) for k in ROLES + ("postgres",)] == [r[0] for r in incumbent["roles"]] and
             self.schema() == self.new["schema"])
        for role in ROLES:
            self.image(role, self.new)
        durable(self.dir / "writers", self.writers())
        durable(self.dir / "candidate-started", self.new["revision"])
        self.up(self.new)

    def commit_pointers(self):
        f = self.dir
        need(self.gate_owned() and self.running_receipt(self.new) == distinct_json(exact(f / "health-receipt").read_bytes())
             and self.writers() == exact(f / "writers").read_text())
        self.pointer_matches(self.old)
        durable(self.pointer / "rollback-images.env", self.pointertext(self.old))
        durable(self.pointer / "current-images.env", self.pointertext(self.new))

    def origin_contract(self):
        # Only loopback, an empty JSON form and no session. 422 means the
        # request reached input validation, not that a user was logged in.
        rev, _ = self.role_image("web", self.new)
        marker = sha(("reader:web:" + rev).encode())
        need(self.run(["docker", "exec", self.ctr("web"), "node", "-e",
                       "fetch('http://127.0.0.1:3000/login',{redirect:'manual'}).then(r=>"
                       "console.log(r.status,r.headers.get('x-chat-reader-build'))).catch(()=>process.exit(1))"],
                      timeout=10) == "200 " + marker)
        foreign = next(o for o in ("https://origin-check.invalid", "https://unregistered.invalid",
                                    "https://another-origin.invalid") if o not in self.origins)
        probe = (
            "import http.client,sys\n"
            "for origin in sys.argv[1:]:\n"
            " c=http.client.HTTPConnection('127.0.0.1',8000,timeout=6)\n"
            " c.request('POST','/api/auth/login',b'{}',{'Origin':origin,'Content-Type':'application/json'})\n"
            " print(c.getresponse().status);c.close()"
        )
        need(self.run(["docker", "exec", self.ctr("api"), "python", "-c", probe] + list(self.origins) +
                      [foreign], timeout=30).splitlines() == ["422", "422", "403"])

    def committed_configuration(self):
        # May run after a crash or after approval expiry: no configuration writes,
        # image switches or migration. Only an exactly committed tuple can reopen.
        f, mod = self.dir, gateway_module()
        stage = exact(f / "staging-job").read_text()
        need(id_valid(stage) and len(self.origins) == 2 and not (f / "schema-attempted").exists())
        record = distinct_json(mod.read_file(JOBS / stage / "alias-stage", private=True))
        plan = record["plan"]
        need(plan["apply_id"] == f.name and plan["prepare_id"] == stage and
             plan["alias"] == self.origins[1] and plan["target"] == self.new["archive_sha256"] and
             plan["from"] == self.old["archive_sha256"] and
             self.ctr("postgres") == record["incumbent"]["roles"][-1][0] and self.protected() == record["mounts"])
        need(self.file_seal() == plan["layout"]["after_seal"] and
             self.fingerprint() == self.fp == exact(f / "alias-health-fp").read_text() and
             self.fp != plan["before_fp"])
        self.verified_config_backup(plan)
        self.pointer_matches(self.new)
        need((self.pointer / "rollback-images.env").read_text() == self.pointertext(self.old))
        self.exclusive()
        self.exact_env(self.new, self.resolved(self.new))
        self.health(self.new)
        self.origin_contract()
        need(self.running_receipt(self.new) == distinct_json(exact(f / "health-receipt").read_bytes()))
        if GATE.exists():
            self.fenced()
            need(self.writers() == exact(f / "writers").read_text())
            durable(f / "alias-authorized-open", self.fp)
        else:
            need(exact(f / "alias-authorized-open").read_text() == self.fp)
        self.reopen(self.new)

    def registration(self):
        """Attest an already deployed pair. No image, data or ingress changes."""
        need(self.dir is None and not os.path.lexists(str(GATE)))
        need(not self.old.get("installed_roles") and not self.new.get("installed_roles"))
        need(self.old["schema"] == self.new["schema"] == self.schema())
        for name, release in (("current-images.env", self.old), ("rollback-images.env", self.new)):
            need(exact(self.pointer / name).read_bytes() == self.pointertext(release).encode())
        self.exclusive()
        self.exact_env(self.old, self.resolved(self.old))
        self.fp = self.fingerprint()
        if len(self.origins) == 2:
            self.registered_gateway()
        else:
            need(len(self.origins) == 1 and self.gateway_expected is None)
        for role in ROLES:
            self.image(role, self.new)
            self.unpatched(self.ctr(role))
        self.health(self.old)
        self.program_public(self.old)
        database = self.sql("SELECT system_identifier,oid FROM pg_control_system(),pg_database "
                            "WHERE datname=current_database() AND NOT pg_is_in_recovery()")
        need(re.fullmatch(r"[0-9]+\|[0-9]+", database))
        binding = [self.fp, database, self.protected(), [self.ctr(k) for k in ROLES + ("postgres",)]]
        need(not os.path.lexists(str(GATE)) and self.inventory().fingerprint() == self.fp)
        return json.dumps({"fingerprint": self.fp, "instance": sha(json.dumps(binding, sort_keys=True).encode())})

    def do(self, op):
        if op == "registration":
            return self.registration()
        if op == "alias-discard":
            need(self.dir is None and not GATE.exists() and self.old == self.new and len(self.origins) == 2)
            self.alias_old()
            self.health(self.old)
            self.program_public(self.old)
            return
        if op == "configuration-committed":
            try:
                return self.committed_configuration()
            except Exception:
                # Only the coordinator calls this for a durably committed pair.
                # If a crash interrupted reopening, never leave an unverified
                # ingress open. Do not overwrite another owner's maintenance flag.
                if not os.path.lexists(str(GATE)):
                    durable(GATE, self.dir.name, 0o640)
                raise
        if op in GATEWAY_OPS:
            return self.gateway_op(op)
        if op.startswith("alias-"):
            return self.alias_op(op)
        if op == "refresh-recovery":
            need(PROFILE.is_file() and not GATE.exists() and self.fingerprint() == self.fp)
            self.pointer_matches(self.old)
            self.live(self.old)
            self.register_recovery()
            return self.fp
        if op in ("audit-hardening", "enroll-hardening"):
            audit = JOBS.parent / "hardening-audit.json"
            need(not GATE.exists() and not self.old.get("installed_roles"))
            self.pointer_matches(self.old)
            self.exclusive()
            self.health(self.old)
            self.program_public(self.old)
            seal = {
                "base": self.file_seal(base_only=True),
                "revision": self.old["revision"],
                "mounts": self.protected(),
                "schema": self.schema(),
                "postgres": self.ctr("postgres"),
                "profile": hashlib.sha256(exact(LIB / "program-profile.yml").read_bytes()).hexdigest(),
                "fingerprint": self.fp,
            }
            if op == "audit-hardening":
                need(not PROFILE.exists() and self.fingerprint() == self.fp)
                durable(audit, json.dumps(seal, sort_keys=True))
            else:
                need(PROFILE.is_file() and json.loads(exact(audit).read_text()) == seal)
                # Even newly read-only roots must undergo a full /changes audit
                # once, not merely be blessed on the strength of a Docker label.
                for k in ROLES:
                    self.unpatched(self.ctr(k))
                return self.fingerprint()
            return
        if op.startswith("program-"):
            return self.program_op(op)
        if op == "classify-program":
            if not PROFILE.is_file():
                raise ValueError("program profile is not enrolled")
            self.program_public(self.old)
            return json.dumps(
                {
                    "mode": "program",
                    "roles": self.new["transition"]["roles"],
                }
            )
        if op in ("enroll", "admit"):
            need(not GATE.exists())
            self.pointer_matches(self.old)
            fp = self.fingerprint()
            self.protected()
            if op == "enroll":
                self.live(self.old)
                if PROFILE.is_file():
                    for role in ROLES:
                        self.unpatched(self.ctr(role))
                need(self.schema() == self.old["schema"])
                return fp
            need(fp == self.fp)
            if self.new["schema"] != self.old["schema"]:
                self.migration_command(self.new)
            self.exclusive()
            self.health(self.old)
            if not self.probe("/api/admin/runtime-status", 401):
                raise PublicProbeFailed()
            durable(
                self.dir / "incumbent",
                json.dumps(self.running_receipt(self.old), sort_keys=True),
            )
            return
        f = self.dir
        old, new = self.old, self.new
        if op == "space":
            plan = distinct_json(exact(f / "plan.json").read_text())
            if plan["mode"] == "program":
                self.program_budget(download_bytes=new["archive_bytes"])
            elif shutil.disk_usage(str(f)).free < new["archive_bytes"] + (128 << 20):
                raise InsufficientSpace()
        elif op == "stage":
            archive = exact(f / "chat-reader-images.tar.gz")
            plan = distinct_json(exact(f / "plan.json").read_text())
            fast = plan["mode"] == "program"
            held = []
            if fast:
                need(PROFILE.is_file() and plan["roles"] == new["transition"]["roles"])
                for role in ROLES:
                    self.image(role, old)
                    held.append(self.role_image(role, old)[1]["rootfs"])
                held.extend(self.release_layers(new, allow_missing=True))
            expanded = archive_admission(archive, new, fast, held)
            if fast:
                self.program_budget(expanded)
            else:
                self.run(
                    ["sh", LIB / "preflight_release_space.sh", archive],
                    env={"UPDATER_VERIFIED_EXPANDED_BYTES": str(expanded)},
                    timeout=3600,
                    quiet=True,
                )
            self.run(["docker", "load", "-i", archive], timeout=3600, quiet=True)
            if fast:
                # Tag bindings may have changed during load. Re-read every one.
                self.immutables.clear()
                self.release_layers(new, allow_missing=False)
            else:
                for role in ROLES:
                    self.image(role, new)
            need(
                self.run(
                    [
                        "docker",
                        "run",
                        "--rm",
                        "--pull=never",
                        "--network=none",
                        "--read-only",
                        "--cap-drop=ALL",
                        "--security-opt=no-new-privileges",
                        "--entrypoint",
                        "alembic",
                        self.images(new)["API_IMAGE"],
                        "heads",
                    ]
                )
                == new["schema"] + " (head)"
            )
        elif op == "restart-preflight":
            # Full-maintenance operations that require a data snapshot must
            # refuse before ingress fencing if this deployment disables it.
            need(self.backups is not None)
            with ThreadPoolExecutor(max_workers=1) as pool:
                budget = pool.submit(
                    self.run,
                    ["sh", LIB / "preflight_release_space.sh", "--retained-images"],
                    timeout=1800,
                    quiet=True,
                )
                self.admission_for_restart()
                budget.result()
        elif op == "fencing":
            need(not GATE.exists())
            durable(GATE, f.name, 0o640)
            self.fenced()
        elif op == "draining":
            need(self.gate_owned())
            poll(self.idle, 180)
            if len(self.origins) > 1:
                self.fenced()
            # -1 waits indefinitely rather than killing an active transaction on timeout.
            self.run(
                ["docker", "stop", "-t", "-1"] + [self.ctr(k) for k in ROLES],
                timeout=300,
            )
            self.stopped()
            need(self.idle())
        elif op == "backup":
            need(self.backups is not None)
            self.stopped()
            self.exclusive()
            need(self.gate_owned())
            if len(self.origins) > 1:
                self.fenced()
            dest = f / "backup"
            dest.mkdir(mode=0o700)
            env = {
                "BACKUP_DIR": str(self.backups),
                "POSTGRES_IMAGE": self.inspect("container", self.ctr("postgres"))["Image"],
            }
            # Keep immutable, per-job backups on the operator's designated backup filesystem.
            sub = self.backups / ("update-" + f.name)
            sub.mkdir(mode=0o700)
            env["BACKUP_DIR"] = str(sub)
            self.run(["sh", LIB / "backup.sh"], env=env, timeout=7200, quiet=True)
            saved = list(sub.glob("chat-reader-*"))
            need(len(saved) == 1)
            # Batch backup publishes only after the independent disk reader
            # and pg_restore verifier have both succeeded.
            exact(saved[0], "dir")
            durable(
                dest / "receipt",
                json.dumps(
                    {
                        "directory": saved[0].name,
                        "manifest": hashlib.sha256((saved[0] / "MANIFEST").read_bytes()).hexdigest(),
                        "mounts": self.protected(),
                    },
                    sort_keys=True,
                ),
            )
        elif op == "migration":
            self.stopped()
            need(self.gate_owned() and exact(f / "backup" / "receipt") and self.schema() == old["schema"])
            if new["schema"] != old["schema"]:
                command = self.migration_command(new)
                self.image("api", new)
                # A partially committed migration must never trigger automatic image rollback.
                durable(f / "schema-attempted", new["schema"])
                self.dc(*command, env=self.images(new), timeout=3600)
            need(self.schema() == new["schema"])
        elif op == "switching":
            incumbent = json.loads(exact(f / "incumbent").read_text())
            self.switch(incumbent, incumbent["config"])
        elif op == "health":
            need(self.gate_owned())

            def validate_layout():
                other = self.inventory()
                need(
                    other.protected() == json.loads(exact(f / "backup" / "receipt").read_text())["mounts"]
                    and other.fingerprint() == self.fp
                )

            with ThreadPoolExecutor(max_workers=1) as pool:
                layout = pool.submit(validate_layout)
                self.health(new)
                layout.result()
            need(self.writers() == exact(f / "writers").read_text())
            durable(
                f / "health-receipt",
                json.dumps(self.running_receipt(new), sort_keys=True),
            )
        elif op == "commit":
            self.commit_pointers()
        elif op in ("unfence", "reconcile-committed"):
            self.pointer_matches(new)
            need(self.running_receipt(new) == json.loads(exact(f / "health-receipt").read_text()))
            if GATE.exists():
                need(self.writers() == exact(f / "writers").read_text())
            if op == "reconcile-committed":
                need(self.fingerprint() == self.fp)
                self.health(new)
            self.reopen(new)
        elif op == "restore-old":
            need(
                not (f / "alias-preflight").exists() and not (f / "schema-attempted").exists()
                and self.schema() == old["schema"]
                and self.fingerprint() == self.fp
            )
            self.pointer_matches(old)
            if GATE.exists():
                need(self.gate_owned())
            # Start the exact original containers, never recreate based on an uncertain pointer.
            if (f / "candidate-started").exists():
                need(
                    self.gate_owned()
                    and (f / "backup" / "receipt").is_file()
                    and all(old[k] == new[k] for k in ("schema", "provider_abi", "job_abi"))
                )
                # Accept no third image, no outstanding writer, and no schema downgrade.
                for role in ROLES:
                    need(
                        self.inspect("container", self.ctr(role))["Image"]
                        in (self.image(role, old), self.image(role, new))
                    )
                need(
                    self.sql(
                        "SELECT NOT EXISTS(SELECT 1 FROM background_jobs WHERE status IN ('queued','processing','cancelling')) AND NOT EXISTS(SELECT 1 FROM imports WHERE status IN ('queued','processing','cancelling'))"
                    )
                    == "t"
                )
                self.dc("stop", "-t", "-1", *ROLES, timeout=300)
                self.stopped()
                self.exclusive()
                need(self.writers() == exact(f / "writers").read_text())
                self.unchanged_files()
                self.up(old)
            else:
                for role in ROLES:
                    need(self.inspect("container", self.ctr(role))["Image"] == self.image(role, old))
                self.dc("start", *ROLES)
            self.health(old)
            self.reopen(old)
        else:
            raise ValueError("unknown operation")

    def unchanged_files(self):
        receipt = json.loads(exact(self.dir / "backup" / "receipt").read_text())
        saved = exact(self.backups / ("update-" + self.dir.name) / receipt["directory"], "dir")
        need(
            self.protected() == receipt["mounts"]
            and hashlib.sha256(exact(saved / "MANIFEST").read_bytes()).hexdigest() == receipt["manifest"]
        )
        # Only on exceptional recovery: compare full stopped-volume tar streams
        # from the same pinned reader (including extra files), not just timestamps.
        for name in sorted(DATA):
            component = name.rsplit("/", 1)[1]
            checksum = next(
                line.split()[0]
                for line in exact(saved / "SHA256SUMS").read_text().splitlines()
                if line.split()[-1] == component + ".tar.gz"
            )
            cmd = [
                "docker",
                "run",
                "--rm",
                "--pull=never",
                "--network=none",
                "--read-only",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges",
                "--volumes-from",
                self.ctr("api") + ":ro",
                "--entrypoint",
                "sh",
                self.image("api", self.old),
                "-c",
                'exec tar -C "$1" -czf - .',
                "sh",
                name,
            ]
            h = hashlib.sha256()
            with subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=self.env,
            ) as proc:
                for chunk in iter(lambda: proc.stdout.read(1024 * 1024), b""):
                    h.update(chunk)
                need(proc.wait() == 0 and h.hexdigest() == checksum)


if __name__ == "__main__":
    try:
        import fcntl  # Linux-only shipping adapter. Serialize surviving child operations after a daemon crash.

        operation = sys.argv[1]
        req = distinct_json(sys.stdin.read())
        lockpath = JOBS.parent / "adapter.lock"
        inherited = req.get("inherited_adapter_lock") is True
        if operation in GATEWAY_OPS or operation.startswith("alias-") or operation == "registration":
            need(inherited and os.geteuid() == 0)
        with (os.fdopen(3, "rb") if inherited else lockpath.open("a")) as lock:
            if inherited:
                need(os.geteuid() == 0 and os.path.samestat(os.fstat(3), lockpath.lstat()))
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | (fcntl.LOCK_NB if inherited else 0))
            no_job = operation in GATEWAY_OPS + ("alias-plan", "alias-discard", "enroll", "audit-hardening", "enroll-hardening", "refresh-recovery", "registration")
            result = Host(req, no_job).do(operation)
        if result:
            print(result)
    except Exception as exc:
        # Root CLI diagnostics only. Never print exception text, request data,
        # paths from approvals, command output, environment or private URLs.
        if isinstance(locals().get("req"), dict) and req.get("inherited_adapter_lock") is True:
            if re.fullmatch("[a-z-]{1,40}", operation):
                sys.stderr.write("adapter refused {} at {}\n".format(operation, refusal_location(exc)))
        sys.exit(73 if isinstance(exc, InsufficientSpace) else 74 if isinstance(exc, PublicProbeFailed) else 1)
