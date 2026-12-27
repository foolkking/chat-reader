"""Optional socket activation of the unmodified Next standalone entry on Linux."""
from contextlib import contextmanager
from functools import partial
import os
from pathlib import Path
import select
import shutil
import socket
import subprocess

from app.core.compact import CompactWorkspace


# A normal exit from a broken entrypoint must not trigger a respawn loop.
_DRAINED = 42


class SupervisorGuard:
    """A continuous stream of page requests must not starve the next poll."""

    def __init__(self, lock, drain):
        self.lock = lock
        self.drain = drain

    def __enter__(self):
        if isinstance(self.lock, CompactWorkspace):
            self.lock.yield_to_credentials()
        if not self.lock.acquire(timeout=5):
            self.drain.set()
            self.lock.acquire()

    def __exit__(self, *_):
        self.lock.release()


def _environment(fd):
    # The API environment also contains database and signing credentials.
    return {
        "PATH": os.environ.get("PATH", os.defpath),
        "NODE_ENV": "production",
        "NEXT_TELEMETRY_DISABLED": "1",
        "APP_ENV": os.environ.get("APP_ENV", "production"),
        "AUTH_ENABLED": os.environ.get("AUTH_ENABLED", "true"),
        "HOSTNAME": "127.0.0.1",
        "PORT": "3000",
        "API_INTERNAL_URL": "http://127.0.0.1:8000",
        "MALLOC_ARENA_MAX": "2",
        "READER_LISTENER_FD": str(fd),
        **{key: os.environ[key] for key in ("TEMP", "TMP", "TMPDIR") if key in os.environ},
    }


def _render(command, fd, shutdown, drain):
    # stdin carries only the drain signal and EOF if the parent dies.
    with subprocess.Popen(command, env=_environment(fd), stdin=subprocess.PIPE, bufsize=0,
                          pass_fds=(fd,)) as child:
        sent = False
        while child.poll() is None and not shutdown.requested:
            if not sent and drain.is_set():
                try:
                    child.stdin.write(b"D")
                except BrokenPipeError:
                    pass  # The idle timer may already have closed the server.
                sent = True
            shutdown.wait(.05)
        if shutdown.requested:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
        elif child.returncode != _DRAINED:
            raise RuntimeError(f"Unexpected standalone Web exit ({child.returncode})")


def _listen(listener, command, guard, drain, *, shutdown):
    # Only Node accepts sockets. Connections arriving during a cold start or
    # a handoff remain on the same kernel listen queue, with no HTTP replay.
    while not shutdown.requested:
        if not select.select([listener], [], [], .25)[0]:
            continue
        if not guard.acquire(timeout=.25):
            continue
        try:
            if not shutdown.requested:
                drain.clear()
                _render(command, listener.fileno(), shutdown, drain)
        finally:
            guard.release()


@contextmanager
def web_listener(entry, guard, drain):
    entry = Path(entry).resolve(strict=True)
    node = shutil.which("node")
    if not entry.is_file() or entry.name != "server.js" or node is None:
        raise RuntimeError("The compact Web listener needs Node and standalone server.js")
    hook = Path(__file__).with_name("compact_web.cjs").resolve(strict=True)
    command = [node, "--optimize-for-size", "--max-semi-space-size=1", "--max-old-space-size=48",
               "--require", str(hook), str(entry)]
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 3000))
        listener.listen(512)
        yield partial(_listen, listener, command, guard, drain)
