"""Dependency-free memory probe, shared by admission and operator commands."""
from functools import cache, lru_cache
from pathlib import PurePosixPath
import sys


def release_idle_heap(*, young_only: bool = False) -> None:
    """Return unused allocator pages. Callers must still measure live headroom."""
    if not sys.platform.startswith("linux"):
        return
    import gc
    if young_only:
        gc.collect(0)
    else:
        gc.collect()
    try:
        import ctypes
        trim = ctypes.CDLL(None).malloc_trim
    except (AttributeError, ImportError, OSError):
        return
    trim(ctypes.c_size_t(0))


@cache
def _windows_counter_types():
    # ctypes caches POINTER(T) globally. Creating T inside each RSS probe keeps
    # every old type alive, so the admission probe itself used to consume RAM.
    import ctypes

    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_uint32), ("PageFaultCount", ctypes.c_uint32),
            *[(name, ctypes.c_size_t) for name in (
                "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage",
            )],
        ]

    class MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("length", ctypes.c_uint32), ("memory_load", ctypes.c_uint32),
            *[(name, ctypes.c_ulonglong) for name in (
                "total_physical", "available_physical", "total_page_file",
                "available_page_file", "total_virtual", "available_virtual",
                "available_extended_virtual",
            )],
        ]

    return Counters, MemoryStatus


def process_resident_memory_bytes() -> int | None:
    """Current RSS, not a historical peak or virtual address-space size."""
    if sys.platform.startswith("linux"):
        try:
            with open("/proc/self/status", encoding="ascii") as handle:
                for line in handle:
                    if line.startswith("VmRSS:"):
                        return int(line.split()[1]) * 1024
        except (OSError, ValueError, IndexError):
            return None
    elif sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        Counters, _ = _windows_counter_types()
        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        try:
            kernel = ctypes.windll.kernel32
            kernel.GetCurrentProcess.restype = wintypes.HANDLE
            probe = ctypes.windll.psapi.GetProcessMemoryInfo
            probe.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
            if probe(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
                return int(counters.WorkingSetSize)
        except (AttributeError, OSError):
            return None
    return None


def process_anonymous_memory_bytes() -> int | None:
    """Resident anonymous pages only. Never use file mappings or shared memory."""
    if sys.platform.startswith("linux"):
        try:
            with open("/proc/self/status", encoding="ascii") as handle:
                for line in handle:
                    if line.startswith("RssAnon:"):
                        _, raw, unit = line.split()
                        value = int(raw)
                        return value * 1024 if value >= 0 and unit == "kB" else None
        except (OSError, ValueError):
            pass
    return None


def available_memory_bytes(*, streaming: bool = False, compact_password: bool = False,
                           object_cache=None) -> int | None:
    if sys.platform.startswith("linux"):
        host_available = _linux_host_available_bytes()
        try:
            if compact_password:
                cgroup_available = _linux_cgroup_available_bytes(compact_password=True)
            elif streaming and object_cache is not None:
                cgroup_available = _linux_cgroup_available_bytes(streaming=True, object_cache=object_cache)
            else:
                cgroup_available = _linux_cgroup_available_bytes(streaming=True) if streaming else _linux_cgroup_available_bytes()
        except (OSError, ValueError):
            # A finite controller with unreadable usage provides no safe
            # headroom estimate. A later check may read the counters again.
            return None
        if host_available is None:
            return cgroup_available
        if cgroup_available is None:
            return host_available
        return min(host_available, cgroup_available)
    if sys.platform == "win32":
        import ctypes

        _, MemoryStatus = _windows_counter_types()
        status = MemoryStatus()
        status.length = ctypes.sizeof(MemoryStatus)
        try:
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.available_physical)
        except (AttributeError, OSError):
            return None
    return None


def effective_total_memory_bytes() -> int | None:
    """Physical capacity constrained by every visible finite cgroup ancestor.

    Availability and capacity are deliberately separate. Swap and reclaimable
    cache are never added to either admission budget.
    """
    if sys.platform == "win32":
        import ctypes

        _, MemoryStatus = _windows_counter_types()
        status = MemoryStatus()
        status.length = ctypes.sizeof(status)
        try:
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.total_physical)
        except (AttributeError, OSError):
            return None
        return None
    if not sys.platform.startswith("linux"):
        return None
    try:
        with open("/proc/meminfo", encoding="ascii") as handle:
            total = next(int(line.split()[1]) * 1024 for line in handle if line.startswith("MemTotal:"))
    except (OSError, ValueError, StopIteration, IndexError):
        return None
    try:
        limit = _linux_cgroup_available_bytes(capacity=True)
    except (OSError, ValueError):
        return None
    return min(total, limit) if limit is not None else total


def linux_host_available_bytes() -> int | None:
    """Physical headroom for sibling services, never a container admission budget."""
    if not sys.platform.startswith("linux"):
        return None
    return _linux_host_available_bytes()


def _linux_host_available_bytes() -> int | None:
    try:
        with open("/proc/meminfo", encoding="ascii") as handle:
            for line in handle:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def _memory_mounts(cgroups: str, mountinfo: str):
    """Resolve the process leaf on each matching v1/v2 mount, without reading counters."""
    process_groups: list[tuple[str, str]] = []
    for row in cgroups.splitlines():
        parts = row.split(":", 2)
        if len(parts) != 3:
            continue
        controllers, group_path = parts[1], parts[2]
        if not controllers:
            process_groups.append(("cgroup2", group_path))
        elif "memory" in controllers.split(","):
            process_groups.append(("cgroup", group_path))

    mounts = []
    for row in mountinfo.splitlines():
        try:
            left, right = row.split(" - ", 1)
            mount_fields = left.split()
            filesystem_fields = right.split()
            filesystem = filesystem_fields[0]
            if filesystem not in {"cgroup", "cgroup2"}:
                continue
            # v1 has separate controller mounts. A CPU-only mount is not an
            # inaccessible memory controller, and must not make capacity unknown.
            if filesystem == "cgroup" and "memory" not in filesystem_fields[2].split(","):
                continue
            mount_root = PurePosixPath(mount_fields[3])
            mount_point = PurePosixPath(mount_fields[4])
            group_path = next(
                path for kind, path in process_groups if kind == filesystem
            )
            process_path = PurePosixPath(group_path)
            relative = process_path.relative_to(mount_root)
        except (IndexError, StopIteration, ValueError):
            continue

        mounts.append((filesystem, mount_root, mount_point, mount_point / relative))
    return bool(process_groups), tuple(mounts)


_cached_memory_mounts = lru_cache(maxsize=1)(_memory_mounts)


@lru_cache(maxsize=32)
def _memory_control_paths(filesystem, mount_point, current_dir):
    """Cache path arithmetic only, including the same ancestor boundary as the probe."""
    parent = current_dir.parent
    if current_dir == mount_point or (parent != mount_point and mount_point not in parent.parents):
        parent = None
    if filesystem == "cgroup2":
        return current_dir / "memory.max", current_dir / "memory.current", parent
    return current_dir / "memory.limit_in_bytes", current_dir / "memory.usage_in_bytes", parent


class ClosedObjectCache:
    """Bound metadata reclaimed from cold, closed objects in one serial write."""

    def __init__(self, leaf, baseline):
        self.leaf = leaf
        self.baseline = baseline
        self.published = 0

    @classmethod
    def start(cls):
        if not sys.platform.startswith("linux"):
            return None
        try:
            _, mounts = _current_memory_mounts()
            if len(mounts) != 1 or mounts[0][0] != "cgroup2":
                return None
            leaf = mounts[0][3]
            with open(leaf / "memory.stat", encoding="ascii") as handle:
                baseline = int(dict(line.split() for line in handle)["slab_reclaimable"])
            return cls(leaf, baseline) if baseline >= 0 else None
        except (OSError, KeyError, ValueError):
            return None

    def estimate(self, directory, values):
        if directory != self.leaf or not self.published:
            return 0
        slab = values.get("slab_reclaimable", -1)
        kernel = values.get("kernel", -1)
        pinned = values.get("slab_unreclaimable", -1)
        if pinned < 0 or slab <= self.baseline or kernel < slab + pinned:
            return 0
        # An ext4 pressure probe reclaimed about half the metadata of 15k
        # closed files. Count at most a third of *new* reclaimable slab,
        # never existing slab or more than 1 KiB per local promotion. Leave
        # at least 4 MiB of the 16 MiB floor independent of metadata.
        return min((slab - self.baseline) // 3, self.published * 1024, 12 << 20)


def _linux_cgroup_reclaimable_file_bytes(current_dir, *, streaming=False, compact_password=False,
                                         object_cache=None):
    """Return a conservative estimate of reclaimable file cache.

    cgroup ``memory.current`` includes page cache. Large imports intentionally
    stream through files and call ``POSIX_FADV_DONTNEED`` where available, but
    the kernel can still leave clean inactive pages charged to the cgroup for a
    while. Treating those pages as permanently resident makes a disk-backed
    import wait forever after an otherwise successful read. Dirty and
    writeback pages remain charged because they still require memory until the
    write completes.
    """
    try:
        values = {}
        with open(current_dir / "memory.stat", encoding="ascii") as handle:
            for line in handle:
                key, raw = line.split(None, 1)
                values[key] = int(raw)
    except (OSError, ValueError):
        # Older or restricted cgroup mounts may expose current/limit without
        # memory.stat. Keep the conservative current-usage calculation there.
        return 0
    inactive = max(0, values.get("inactive_file", values.get("total_inactive_file", 0)))
    dirty = max(0, values.get("file_dirty", values.get("total_file_dirty", 0)))
    writeback = max(0, values.get("file_writeback", values.get("total_file_writeback", 0)))
    clean = max(0, inactive - dirty - writeback)
    # A second pass over an archive promotes pages onto the active file LRU.
    # Only an already admitted, serial streaming job can count clean unmapped
    # pages there. Never add the two estimates: their file pages overlap.
    fields = ("active_file", "inactive_file", "file", "file_mapped", "shmem",
              "unevictable", "file_dirty", "file_writeback")
    if (streaming or compact_password) and all(values.get(key, -1) >= 0 for key in fields):
        regular = min(values["file"] - values["shmem"], inactive + values["active_file"])
        if compact_password:
            # A short, exclusive password calculation can evict clean
            # executable pages. Leave at least 12 MiB and a quarter of
            # the mapped footprint for hot code and refaults. Promotion
            # between the kernel's two file lists does not free memory.
            # Do not count anonymous, tmpfs, locked, dirty or writeback pages.
            keep = max(12 << 20, values["file_mapped"] // 4)
            clean = max(clean, regular - keep - values["unevictable"] - dirty - writeback)
        else:
            clean = max(clean, regular - values["file_mapped"] - values["unevictable"] - dirty - writeback)
            if object_cache is not None and regular >= 0:
                clean += object_cache.estimate(current_dir, values)
    return clean


def _current_memory_mounts():
    with open("/proc/self/cgroup", encoding="ascii") as handle:
        cgroups = handle.read()
    with open("/proc/self/mountinfo", encoding="ascii") as handle:
        mountinfo = handle.read()

    # Re-read both documents every time. Only identical, small snapshots can
    # reuse the path resolution. All limits and usages below are always live.
    resolve = _cached_memory_mounts if len(cgroups) + len(mountinfo) <= 64 * 1024 else _memory_mounts
    return resolve(cgroups, mountinfo)


def worker_pressure_snapshot():
    """Sample only the current cgroup's counters. Neither identifies a victim."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        _, mounts = _current_memory_mounts()
    except (OSError, ValueError):
        return None
    for filesystem, _, _, leaf in mounts:
        if filesystem != "cgroup2":
            continue
        counters = {}
        for filename, field, label in (
            ("cpu.stat", "throttled_usec", "cgroup_throttled_us"),
            ("memory.events", "oom_kill", "cgroup_oom_kills"),
        ):
            try:
                with open(leaf / filename, encoding="ascii") as handle:
                    for line in handle:
                        key, value = line.split()
                        if key == field:
                            current = int(value)
                            if current >= 0:
                                counters[label] = current
                            break
            except (OSError, ValueError):
                continue
        if counters:
            return leaf, counters
    return None


def pending_file_write_bytes() -> int:
    """A hint for choosing whether to wait. These pages are still charged."""
    if not sys.platform.startswith("linux"):
        return 0
    try:
        _, mounts = _current_memory_mounts()
        for filesystem, _, _, leaf in mounts:
            if filesystem != "cgroup2":
                continue
            with open(leaf / "memory.stat", encoding="ascii") as handle:
                fields = dict(line.split() for line in handle)
            dirty, writing = int(fields["file_dirty"]), int(fields["file_writeback"])
            return dirty + writing if min(dirty, writing) >= 0 else 0
    except (OSError, KeyError, ValueError):
        return 0
    return 0


def _linux_cgroup_available_bytes(*, capacity: bool = False, streaming: bool = False,
                                  compact_password: bool = False, object_cache=None) -> int | None:
    """Return the tightest visible cgroup memory headroom, when limited.

    `/proc/meminfo` reports host memory inside many containers. Prefer the
    smaller cgroup headroom so an import cannot be admitted based on memory
    the process is not allowed to use. Walk ancestors as a parent slice may
    impose a tighter limit than the process leaf.
    """
    has_controller, mounts = _current_memory_mounts()
    tightest: int | None = None
    for filesystem, mount_root, mount_point, current_dir in mounts:
        leaf = current_dir
        while current_dir is not None:
            limit_path, usage_path, parent = _memory_control_paths(filesystem, mount_point, current_dir)
            try:
                with open(limit_path, encoding="ascii") as handle:
                    limit_text = handle.read().strip()
            except FileNotFoundError:
                # The real v2 hierarchy root has no memory.max. It is only
                # unlimited when /proc actually exposes that root; a missing
                # container/descendant control file is still an unknown probe.
                if filesystem == "cgroup2" and mount_root == PurePosixPath("/") and current_dir == mount_point:
                    break
                raise
            if filesystem != "cgroup2" or limit_text != "max":
                limit = int(limit_text)
                if limit < 0:
                    raise ValueError("Invalid cgroup memory limit.")
                # The v1 unlimited sentinel can also occur in emulation.
                if limit < (1 << 60):
                    usage = 0
                    if not capacity:
                        # Missing usage for a finite root is distinct from
                        # the real hierarchy root having no limit file.
                        with open(usage_path, encoding="ascii") as handle:
                            usage = int(handle.read().strip())
                        if usage < 0:
                            raise ValueError("Invalid cgroup memory usage.")
                        if compact_password and filesystem == "cgroup2" and current_dir == leaf:
                            reclaimable = _linux_cgroup_reclaimable_file_bytes(current_dir, compact_password=True)
                        elif streaming and object_cache is not None and filesystem == "cgroup2" and current_dir == leaf:
                            reclaimable = _linux_cgroup_reclaimable_file_bytes(
                                current_dir, streaming=True, object_cache=object_cache,
                            )
                        else:
                            reclaimable = _linux_cgroup_reclaimable_file_bytes(current_dir, streaming=streaming)
                        usage = max(0, usage - reclaimable)
                    available = max(0, limit - usage)
                    tightest = available if tightest is None else min(tightest, available)

            current_dir = parent
    if has_controller and not mounts:
        # An advertised controller with no readable matching mount is unknown,
        # not proof that the process may use all host memory.
        raise OSError("The cgroup memory mount could not be resolved.")
    return tightest
