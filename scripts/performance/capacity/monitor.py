"""Linux cgroup v2 collector, outside the measured group; never changes a control file."""

import json
import os
import shutil
import stat
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from truth import Reject, check

ROLES = {"postgres", "nginx", "api", "worker", "web"}
BOOT_STEPS = {"check", "initdb", "migration", "account", "quota", "start", "services", "service_exit"}
MIB = 1024**2
FLOOR = 1536 * MIB


def now():
    return datetime.now(timezone.utc).isoformat()


def read(path):
    return path.read_text(encoding="ascii", errors="replace").strip()


def pairs(raw):
    return {k: int(v) for k, v in (s.split() for s in raw.splitlines() if s)}


def marker(wire, name):
    try:
        with (wire / name).open("rb") as f:
            return f.read(64).decode("ascii", errors="replace").strip()
    except OSError:
        return ""


def boot_step(wire):
    step = marker(wire, "step")
    return step if step in BOOT_STEPS else "docker"


def boot_diagnostics(wire):
    data = {"step": boot_step(wire)}
    for name, key in (("error-line", "script_line"), ("stopped", "script_exit")):
        value = marker(wire, name)
        if value.isdecimal() and len(value) <= 6:
            data[key] = int(value)
    parts = marker(wire, "service-exit").split()
    if (len(parts) == 2 and parts[0] in ROLES | {"unknown", "compact", "preload"}
            and parts[1].isdecimal() and 0 <= int(parts[1]) <= 255):
        data.update(service=parts[0], exit_code=int(parts[1]))
    return data


def group_for(pid, cid, tier):
    check(pid > 1, "invalid_pid")
    raw = read(Path(f"/proc/{pid}/cgroup"))
    check(raw.startswith("0::/") and cid in raw and "\n" not in raw, "private_cgroup")
    root = Path("/sys/fs/cgroup")
    group = (root / raw[4:]).resolve(strict=True)
    check(group.is_relative_to(root) and group != root and cid in group.name, "foreign_cgroup")
    check(read(group / "cpu.max") == "100000 100000", "cpu_limit")
    check(read(group / "memory.max") == str(tier * MIB), "memory_limit")
    check(read(group / "memory.swap.max") == "0", "swap_limit")
    check(str(pid) in read(group / "cgroup.procs").split(), "pid_mismatch")
    for parent in group.parents:
        if parent == root:
            break
        if (parent / "memory.max").exists():
            m = read(parent / "memory.max")
            check(m == "max" or int(m) >= tier * MIB, "ancestor_memory")
        if (parent / "cpu.max").exists():
            quota, period = read(parent / "cpu.max").split()
            check(quota == "max" or int(quota) >= int(period), "ancestor_cpu")
    return group


def role(comm, cmd):
    if "/lab/preload.py" in cmd and comm in ("reader-api", "reader-worker"):
        return comm.removeprefix("reader-")
    if comm.startswith("postgres"):
        return "postgres"
    if comm == "nginx":
        return "nginx"
    if "app.workers.compact_server --web-entry " in cmd:
        return "api_supervisor"
    if "uvicorn app.main:app" in cmd or "uvicorn measure_progress:app" in cmd:
        return "api"
    if "app.workers.import_worker" in cmd:
        return "worker"
    if "app.workers.execution_child" in cmd:
        return "worker_executor"
    if comm.startswith(("node", "next-server")) or "apps/web/server.js" in cmd:
        return "web"
    return "setup_and_other"


def process_memory(proc):
    """Only read aggregate counters. A different UID may hide smaps_rollup."""
    try:
        fields = {}
        for line in read(proc / "smaps_rollup").splitlines():
            name, _, value = line.partition(":")
            if name in ("Pss", "Pss_Anon", "Pss_File", "Pss_Shmem", "Private_Dirty"):
                size, unit = value.split()
                if unit != "kB" or not size.isdecimal():
                    return {}
                fields[name.lower()] = int(size) * 1024
        return fields if "pss" in fields else {}
    except (OSError, ValueError):
        return {}


def anonymous_rss(proc):
    """RSS counts shared pages per process. Never fill a missing PSS with it."""
    try:
        for line in read(proc / "status").splitlines():
            if line.startswith("RssAnon:"):
                size, unit = line.partition(":")[2].split()
                if size.isdecimal() and unit == "kB":
                    return int(size) * 1024
    except (OSError, ValueError):
        pass
    return None


def unlinked_files(proc, objects):
    """Deduplicate live regular files by inode. Never read or log filenames."""
    try:
        with os.scandir(proc / "fd") as entries:
            for entry in entries:
                try:
                    info = entry.stat()
                except FileNotFoundError:
                    continue  # Closed between listing and stat.
                if info.st_nlink == 0 and stat.S_ISREG(info.st_mode):
                    objects[info.st_dev, info.st_ino] = info.st_blocks * 512
    except OSError:
        return False
    return True


def processes(group, descriptors=None):
    stats = {}
    objects = {}
    for pid in read(group / "cgroup.procs").split():
        p = Path("/proc") / pid
        try:
            name = role(read(p / "comm"), read(p / "cmdline").replace("\x00", " "))
            info = read(p / "stat").rsplit(")", 1)[1].split()
            rss = int(info[21]) * os.sysconf("SC_PAGE_SIZE")
            ticks = int(info[11]) + int(info[12])
            waited = int(info[13]) + int(info[14])
        except (OSError, IndexError):
            continue
        if descriptors is not None and not unlinked_files(p, objects):
            descriptors["unreadable_processes"] += 1
        r = stats.setdefault(name, dict(processes=0, rss=0, cpu_ticks_live=0, cpu_ticks_reaped=0, pss_processes=0,
                                        rss_anon_processes=0))
        r["processes"] += 1
        r["rss"] += rss
        r["cpu_ticks_live"] += ticks
        # Include CPU from short-lived executors and database backends once
        # reaped. It belongs to the parent's tree, not the parent's own work.
        r["cpu_ticks_reaped"] += waited
        anon = anonymous_rss(p)
        if anon is not None:
            r["rss_anon_processes"] += 1
            r["rss_anon"] = r.get("rss_anon", 0) + anon
        mem = process_memory(p)
        if mem:
            r["pss_processes"] += 1
            for key, value in mem.items():
                r[key] = r.get(key, 0) + value
    if descriptors is not None:
        descriptors.update(files=len(objects), allocated_bytes=sum(objects.values()))
    return stats


def snapshot(group, storage):
    m = pairs(read(group / "memory.stat"))
    available = next(
        int(s.split()[1]) * 1024
        for s in read(Path("/proc/meminfo")).splitlines()
        if s.startswith("MemAvailable:")
    )
    io = {}
    for line in read(group / "io.stat").splitlines():
        for pair in line.split()[1:]:
            key, value = pair.split("=")
            io[key] = io.get(key, 0) + int(value)
    descriptors = {"unreadable_processes": 0}
    return dict(
        current=int(read(group / "memory.current")),
        peak=int(read(group / "memory.peak")),
        swap=int(read(group / "memory.swap.current")),
        memory_events=pairs(read(group / "memory.events")),
        memory={key: m.get(key) for key in (
            "anon", "file", "kernel", "shmem", "inactive_file", "active_file",
            "file_mapped", "unevictable", "file_dirty",
            "file_writeback", "slab_reclaimable", "slab_unreclaimable",
        )},
        cpu=pairs(read(group / "cpu.stat")),
        io=io,
        roles=processes(group, descriptors),
        unlinked=descriptors,
        host_available=available,
        free={k: shutil.disk_usage(v).free for k, v in storage.items()},
    )


def stop_reason(m, elapsed, stopped):
    if m["memory_events"].get("oom_kill", 0) > 0:
        return "cgroup_oom_kill"
    if m["memory_events"].get("oom", 0) > 0:
        return "cgroup_oom"
    if m["swap"] != 0:
        return "swap_contract"
    if min(m["free"].values()) < FLOOR:
        return "disk_protection"
    if stopped:
        return "service_exited"
    if elapsed > 9000:
        return "observation_timeout"
    return None


def classify(reason):
    if reason in ("cgroup_oom", "cgroup_oom_kill"):
        return "oom"
    if reason in ("disk_protection", "insufficient_disk", "host_memory", "preflight", "memory_retry_loop"):
        return "resource_blocked"
    if reason in ("observation_timeout", "TimeoutError", "socket_timeout"):
        return "observation_stopped"
    return "failed"


class Run:
    def __init__(self, work, out, tier, storage, remove, *, compact=False):
        self.work = work
        self.out = out
        self.tier = tier
        self.storage = storage
        self.remove = remove
        self.compact = compact
        self.lock = threading.RLock()
        self.start = time.monotonic()
        self.stop = threading.Event()
        self.phase = "startup"
        self.ready_at = None
        self.reason = None
        self.last = {}
        self.peak = 0
        self.rss = {}
        self.rss_anon = {}
        self.high = {}
        self.anon_high = {}
        self.unlinked_high = {}
        self.pss = {}
        self.collector = dict(samples=0, wall_ns=0, thread_cpu_ns=0)
        self.steps = {}
        self.thread = None
        self.online = False
        self.free = {k: shutil.disk_usage(v).free for k, v in storage.items()}
        self.minimum = self.free.copy()
        self.log(
            "start",
            memory_bytes=tier * MIB,
            swap_bytes=0,
            quota_us=100000,
            period_us=100000,
            initial_free=self.free,
            clk_tck=os.sysconf("SC_CLK_TCK"),
        )

    def log(self, kind, **values):
        with self.lock:
            event = dict(
                utc=now(),
                seconds=round(time.monotonic() - self.start, 4),
                stage=self.phase,
                event=kind,
                **values,
            )
            with (self.out / "events.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(event, separators=(",", ":")) + "\n")

    def attach(self, pid, cid):
        self.group = group_for(pid, cid, self.tier)
        self.sample()
        self.thread = threading.Thread(target=self.watch, daemon=True)
        self.thread.start()

    def guard(self):
        if self.reason:
            raise Reject(self.reason)

    def sample(self):
        with self.lock:
            self.guard()
            # The observer lives outside the service cgroup. Count only this
            # thread, whether sampled by the watchdog or a stage boundary.
            started = time.perf_counter_ns()
            cpu_started = time.thread_time_ns()
            m = snapshot(self.group, self.storage)
            self.last = m
            self.peak = max(self.peak, m["peak"])
            self.high[self.phase] = max(self.high.get(self.phase, 0), m["current"])
            anon = m.get("memory", {}).get("anon")
            if anon is not None:
                self.anon_high[self.phase] = max(self.anon_high.get(self.phase, 0), anon)
            if (open_files := m.get("unlinked")) is not None:
                self.unlinked_high[self.phase] = max(
                    self.unlinked_high.get(self.phase, 0), open_files["allocated_bytes"])
            for k, v in m["roles"].items():
                self.rss[k] = max(self.rss.get(k, 0), v["rss"])
                if "rss_anon" in v and v["rss_anon_processes"] == v["processes"]:
                    self.rss_anon[k] = max(self.rss_anon.get(k, 0), v["rss_anon"])
                if "pss" in v and v["pss_processes"] == v["processes"]:
                    self.pss[k] = max(self.pss.get(k, 0), v["pss"])
            for k, v in m["free"].items():
                self.minimum[k] = min(self.minimum[k], v)
            step = boot_step(self.work / "wire")
            self.log("sample", boot_step=step, **m,
                     collection_wall_ns=time.perf_counter_ns() - started,
                     collection_thread_cpu_ns=time.thread_time_ns() - cpu_started)
            # Include event serialization and the write in the aggregate cost.
            # pg_activity is a separate external process timed by Probe.
            self.collector["samples"] += 1
            self.collector["wall_ns"] += time.perf_counter_ns() - started
            self.collector["thread_cpu_ns"] += time.thread_time_ns() - cpu_started
            reason = stop_reason(m, time.monotonic() - self.start, (self.work / "wire" / "stopped").exists())
            if reason:
                self.reason = reason
                raise Reject(reason)
            return m

    def watch(self):
        while not self.stop.wait(0.5 if not self.online else 1):
            try:
                self.sample()
            except Exception as error:
                if not self.stop.is_set():
                    self.reason = self.reason or ("monitor_" + type(error).__name__)
                    self.log("guard_stop", reason=self.reason)
                    self.remove()
                return

    def require_services(self, reason):
        m = self.sample()
        if self.compact:
            # The API and supervisor share one address space. Count its memory
            # once and separately require a fresh worker heartbeat in PostgreSQL.
            check(self.tier in (256, 512) and
                  {"postgres", "nginx", "api_supervisor", "web"} <= set(m["roles"]), reason)
            check(m["roles"]["api_supervisor"]["processes"] == 1, "unexpected_compact_processes")
        else:
            check(ROLES <= set(m["roles"]), reason)

    def ready(self):
        self.require_services("missing_service")
        proof = json.loads((self.work / "wire" / "proof.json").read_bytes())
        check(proof["effective_memory_bytes"] == self.tier * MIB, "app_memory")
        self.log("proof", **proof)
        self.ready_at = round(time.monotonic() - self.start, 4)
        self.online = True

    @contextmanager
    def stage(self, name):
        self.phase = name
        start = self.sample()
        self.log("stage_started")
        begin = time.monotonic()
        success = False
        try:
            yield
            success = True
        finally:
            elapsed = round(time.monotonic() - begin, 4)
            sample_error = None
            if not self.reason:
                try:
                    self.sample()
                except Exception as error:
                    sample_error = error
            metrics = dict(
                completed=success and sample_error is None and self.reason is None,
                cpu_usec=self.last["cpu"]["usage_usec"] - start["cpu"]["usage_usec"],
                sampled_current_peak=self.high.get(name),
                kernel_peak_so_far=self.peak,
            )
            # The JSONL envelope owns `seconds` (time since run start).
            # Pair comparisons consume the phase duration in stage_stats[name].seconds.
            self.steps[name] = dict(seconds=elapsed, **metrics)
            self.log("stage_finished", stage_seconds=elapsed, **metrics)
            if success:
                if sample_error is not None:
                    raise sample_error
                self.guard()

    def finish(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=40)
        return dict(
            boot=boot_diagnostics(self.work / "wire"),
            ready_s=self.ready_at,
            stage=self.phase,
            elapsed_s=round(time.monotonic() - self.start, 4),
            group_memory_peak=self.peak or None,
            roles_rss_sampled_peak=self.rss,
            roles_rss_anon_complete_sample_peak=self.rss_anon,
            roles_pss_complete_sample_peak=self.pss,
            collector_including_log=self.collector.copy(),
            sampled_anon_peak=self.anon_high,
            sampled_visible_unlinked_allocated_bytes=self.unlinked_high,
            stage_stats=self.steps,
            sampled_current_peak=self.high,
            final_sample=self.last,
            disk_free_min=self.minimum,
            observed_disk_delta={k: self.free[k] - self.minimum[k] for k in self.free},
        )
