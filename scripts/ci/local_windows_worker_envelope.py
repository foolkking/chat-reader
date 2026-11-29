"""Local Windows analogue of the Linux worker envelope. Starts a disposable PG test under one hard 640 MiB job object."""
import ctypes as c, os, sys, subprocess, json
from ctypes import wintypes as w
from pathlib import Path
from tempfile import mkdtemp

if sys.platform != "win32":
    raise SystemExit("Windows fixture only")
if (
    os.environ.get("DATABASE_URL")
    != "postgresql+psycopg://reader_synthetic@127.0.0.1:56379/release_test"
    or os.environ.get("SETTINGS_POSTGRES_INTEGRATION") != "1"
):
    raise SystemExit("Requires the named local disposable database and opt-in")
root = Path(os.environ["TEMP"]).resolve(strict=True)
if not any(
    root.is_relative_to(path) and root != path
    for path in (Path("E:/chat-reader-temp"), Path("C:/Users/86182/Desktop/wkkk"))
):
    raise SystemExit("Set TEMP inside an approved per-task directory")
basetemp = Path(mkdtemp(dir=root, prefix="worker-envelope-")) / "db-test"
K = c.WinDLL("kernel32", use_last_error=True)


class Basic(c.Structure):
    _fields_ = [
        ("per_process_time", c.c_int64),
        ("per_job_time", c.c_int64),
        ("flags", w.DWORD),
        ("min_ws", c.c_size_t),
        ("max_ws", c.c_size_t),
        ("active", w.DWORD),
        ("affinity", c.c_size_t),
        ("priority", w.DWORD),
        ("scheduling", w.DWORD),
    ]


class Ext(c.Structure):
    _fields_ = [
        ("basic", Basic),
        ("io", c.c_uint64 * 6),
        ("process_limit", c.c_size_t),
        ("job_limit", c.c_size_t),
        ("process_peak", c.c_size_t),
        ("job_peak", c.c_size_t),
    ]


for name, args, ret in [
    ("CreateJobObjectW", [c.c_void_p, w.LPCWSTR], w.HANDLE),
    ("SetInformationJobObject", [w.HANDLE, c.c_int, c.c_void_p, w.DWORD], w.BOOL),
    ("AssignProcessToJobObject", [w.HANDLE, w.HANDLE], w.BOOL),
    (
        "QueryInformationJobObject",
        [w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.c_void_p],
        w.BOOL,
    ),
    ("CloseHandle", [w.HANDLE], w.BOOL),
]:
    f = getattr(K, name)
    f.argtypes = args
    f.restype = ret
job = K.CreateJobObjectW(None, None)
limit = Ext()
limit.basic.flags = 0x200 | 0x2000
limit.job_limit = 640 * 1024**2
if not job or not K.SetInformationJobObject(job, 9, c.byref(limit), c.sizeof(limit)):
    raise c.WinError(c.get_last_error())
# Child waits for admission before executing pytest. Every spawned executor inherits the same job.
program = "import sys; assert sys.stdin.buffer.readline()==b'begin\\n'; import pytest; raise SystemExit(pytest.main(sys.argv[1:]))"
p = subprocess.Popen(
    [
        sys.executable,
        "-c",
        program,
        "-s",
        "-q",
        "--basetemp=" + str(basetemp),
        "tests/test_extension_parallel.py",
    ],
    stdin=subprocess.PIPE,
)
try:
    if not K.AssignProcessToJobObject(job, int(p._handle)):
        raise c.WinError(c.get_last_error())
    p.communicate(b"begin\n", timeout=360)
    if not K.QueryInformationJobObject(job, 9, c.byref(limit), c.sizeof(limit), None):
        raise c.WinError(c.get_last_error())
    print(
        json.dumps(
            {
                "hardJobBytes": limit.job_limit,
                "peakJobBytes": limit.job_peak,
                "peakProcessBytes": limit.process_peak,
                "exit": p.returncode,
            }
        ),
        flush=True,
    )
finally:
    if p.poll() is None:
        p.kill()
        p.wait()
    K.CloseHandle(job)
raise SystemExit(p.returncode)
