"""Observe only children of the disposable CLI. Never stop a discovered PID."""
import os
from pathlib import Path
import re


def adapter_child(parent, wanted, proc=Path("/proc")):
    # Linux lists children by the *creating thread*, not by thread group.
    # Go can enter os/exec from a thread other than the group leader.
    children = set()
    for listing in (proc / str(parent) / "task").glob("*/children"):
        try:
            children.update(listing.read_text("ascii").split())
        except FileNotFoundError:
            continue
    matched = set()
    for pid in children:
        if not pid.isascii() or not pid.isdecimal():
            raise RuntimeError("invalid child identifier")
        try:
            task = proc / pid
            ppid = re.search(rb"(?m)^PPid:[ \t]+([0-9]+)$", (task / "status").read_bytes())
            if ppid and int(ppid[1]) == parent and (task / "cmdline").read_bytes().split(b"\0") == wanted:
                matched.add(pid)
        except (FileNotFoundError, ProcessLookupError):
            continue  # transient helper/OS thread exited during the observation
    if len(matched) > 1:
        raise RuntimeError("ambiguous adapter children")
    return next(iter(matched), None)


def request_sent(parent, child, proc=Path("/proc")):
    # os/exec copies its JSON request into a pipe from a Go goroutine. Stopping
    # all Go threads at exec time can strand the child waiting for stdin. Wait
    # for the parent's pipe endpoint to close; never read the request itself.
    try:
        pipe = os.readlink(proc / str(child) / "fd/0")
        if not re.fullmatch(r"pipe:\[[0-9]+\]", pipe):
            return False
        for fd in (proc / str(parent) / "fd").iterdir():
            try:
                if os.readlink(fd) == pipe:
                    return False
            except (FileNotFoundError, ProcessLookupError):
                continue
        return True
    except (FileNotFoundError, ProcessLookupError):
        return False


def adapter_idle(path):
    import fcntl

    # Do not create the file, wait unboundedly or unlink the lock. Closing our
    # probe immediately releases it. This is the same inode the adapter inherits.
    with path.open("r+b") as probe:
        try:
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True
