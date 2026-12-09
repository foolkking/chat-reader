"""Synthetic procfs regressions; the release matrix separately uses a real kernel."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from rehearsal_process import adapter_child, adapter_idle, request_sent


class ObserverTests(unittest.TestCase):
    def setUp(self):
        fs = tempfile.TemporaryDirectory()
        self.addCleanup(fs.cleanup)
        self.proc = Path(fs.name)
        self.argv = [b"/usr/bin/python3", b"-I", b"/synthetic/host.py", b"gateway-accept", b""]
        self.entry("410/task/410/children", b"")
        self.entry("410/task/417/children", b"629")
        self.entry("629/status", b"Name:\tpython3\nPPid:\t410\n")
        self.entry("629/cmdline", b"\0".join(self.argv))

    def entry(self, path, data):
        p = self.proc / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def test_matching_child_from_nonleader_thread(self):
        self.assertEqual(adapter_child(410, self.argv, self.proc), "629")
        self.entry("410/task/410/children", b"629")
        self.entry("410/task/417/children", b"")
        self.assertEqual(adapter_child(410, self.argv, self.proc), "629")

    def test_wrong_parent_wrong_operation_and_exited_child(self):
        self.entry("629/status", b"PPid:\t411\n")
        self.assertIsNone(adapter_child(410, self.argv, self.proc))
        self.entry("629/status", b"PPid:\t410\n")
        self.assertIsNone(adapter_child(410, self.argv[:-2] + [b"alias-commit", b""], self.proc))
        (self.proc / "629/status").unlink()
        self.assertIsNone(adapter_child(410, self.argv, self.proc))

    def test_ambiguous_children_do_not_select_a_fault(self):
        self.entry("410/task/410/children", b"630")
        self.entry("630/status", b"PPid:\t410\n")
        self.entry("630/cmdline", b"\0".join(self.argv))
        with self.assertRaises(RuntimeError):
            adapter_child(410, self.argv, self.proc)

    def test_no_stop_until_parent_has_finished_writing_request(self):
        self.entry("629/fd/0", b"pipe:[272]")
        self.entry("410/fd/6", b"pipe:[272]")
        self.entry("410/fd/9", b"pipe:[199]")
        # Regular synthetic files stand in for procfs links; no real pipe,
        # process or signal is used by this platform-independent test.
        with patch("rehearsal_process.os.readlink", side_effect=lambda p: p.read_text("ascii")):
            self.assertFalse(request_sent(410, 629, self.proc))
            (self.proc / "410/fd/6").unlink()
            self.assertTrue(request_sent(410, 629, self.proc))
            self.entry("629/fd/0", b"/dev/null")
            self.assertFalse(request_sent(410, 629, self.proc))
            (self.proc / "629/fd/0").unlink()
            self.assertFalse(request_sent(410, 629, self.proc))

    def test_probe_never_creates_lock_and_distinguishes_contention(self):
        path = self.proc / "adapter.lock"
        lock = Mock(LOCK_EX=2, LOCK_NB=4)
        with patch.dict(sys.modules, {"fcntl": lock}):
            with self.assertRaises(FileNotFoundError):
                adapter_idle(path)
            self.assertFalse(path.exists())
            path.write_bytes(b"unchanged")
            lock.flock.side_effect = [BlockingIOError(), None]
            self.assertFalse(adapter_idle(path))
            self.assertTrue(adapter_idle(path))
            for call in lock.flock.call_args_list:
                f, flags = call.args
                self.assertTrue(f.closed)
                self.assertEqual(flags, 6)
            self.assertEqual(path.read_bytes(), b"unchanged")
