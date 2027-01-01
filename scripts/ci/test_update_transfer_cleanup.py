"""Only synthetic files in this test's dedicated transfer directory are eligible."""
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "cleanup_release_transfer.py"
OLD = "chat-reader-images-old.tar.gz"
HASH = hashlib.sha256(b"complete transfer").hexdigest()


class TransferCleanup(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name).resolve()
        for name in ("current", "rollback", "active.part", "last-recovery-point", "shared-layer"):
            (self.root / name).write_bytes(name.encode())
        (self.root / "another-job").mkdir()
        self.old = self.root / OLD
        self.old.write_bytes(b"complete transfer")

    def check_report(self, *options, expected=0):
        result = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--transfer-dir", str(self.root),
             "--keep", "current", "--keep", "rollback", *options],
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, expected, result.stderr)
        for name in ("current", "rollback", "active.part", "last-recovery-point", "shared-layer"):
            self.assertEqual((self.root / name).read_bytes(), name.encode())
        self.assertTrue((self.root / "another-job").is_dir())
        return result.stdout

    def test_unclaimed_files_are_never_candidates(self):
        self.assertIn("candidates=0", self.check_report())
        self.assertIn("candidates=0", self.check_report("--execute"))
        self.assertTrue(self.old.exists())

    def test_scope_digest_and_hardlinks_are_checked_before_deletion(self):
        for name in ("../" + OLD, "last-recovery-point", "active.part", "another-job"):
            self.check_report("--retire", name, HASH, "--execute", expected=2)
        self.check_report("--keep", OLD, "--retire", OLD, HASH, "--execute", expected=2)
        self.check_report("--retire", OLD, "0" * 64, "--execute", expected=1)
        (self.root / "still-referenced").hardlink_to(self.old)
        self.check_report("--retire", OLD, HASH, "--execute", expected=1)
        self.assertEqual(self.old.read_bytes(), b"complete transfer")

    def test_completed_transfer_requires_a_verified_unreferenced_file(self):
        approved = ("--retire", OLD, HASH)
        if sys.platform.startswith("linux"):
            with self.old.open("rb"):
                self.check_report(*approved, "--execute", expected=1)
            link = self.root / "chat-reader-images-linked.tar.gz"
            link.symlink_to(self.old)
            self.check_report("--retire", link.name, HASH, "--execute", expected=1)
        report = self.check_report(*approved)
        self.assertIn("candidates=1", report)
        self.assertIn("candidate_bytes=17", report)
        self.assertTrue(self.old.exists())
        if sys.platform.startswith("linux"):
            result = self.check_report(*approved, "--execute")
            self.assertIn("removed_bytes=17", result)
            self.assertFalse(self.old.exists())
        else:
            self.check_report(*approved, "--execute", expected=1)
            self.assertTrue(self.old.exists())
