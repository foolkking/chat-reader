"""The disposable updater copy may expose only a safe enrollment code location."""

from pathlib import Path
import importlib.util
import re
import subprocess
import tempfile
import unittest

PATCH_SCRIPT = Path(__file__).with_name("enable-updater-lab-diagnostics.py")
SPEC = importlib.util.spec_from_file_location("updater_lab_diagnostics", PATCH_SCRIPT)
PATCH_MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PATCH_MODULE)
patch = PATCH_MODULE.patch


ROOT = Path(__file__).parents[2]
SOURCE = ROOT / "deploy/updater/main.go"
SAFE_LOCATION = re.compile(
    r"(?m)^adapter refused enroll at (?:host|gateway_config)\.py:[0-9]+$"
)


class UpdaterLabDiagnosticsTests(unittest.TestCase):
    def test_patch_is_applied_only_to_a_copied_go_source_file(self):
        original = SOURCE.read_text()
        with tempfile.TemporaryDirectory() as directory:
            copied = Path(directory) / "main.go"
            copied.write_text(original)
            patch(copied)
            modified = copied.read_text()

        self.assertEqual(SOURCE.read_text(), original)
        self.assertIn('var adapterStderr bytes.Buffer', modified)
        self.assertIn('if op == "enroll" {', modified)
        self.assertIn(r'(host|gateway_config)\.py:[0-9]+$', modified)
        self.assertIn("fmt.Fprintln(os.Stderr, location)", modified)
        self.assertIn('return "", errors.New("host_check_failed")', modified)
        self.assertIn('if op != "enroll" {', modified)
        self.assertIn('cmd.Stderr = os.Stderr', modified)

    def test_diagnostic_filter_accepts_only_safe_file_and_line(self):
        accepted = (
            "adapter refused enroll at host.py:123",
            "adapter refused enroll at gateway_config.py:9",
        )
        for value in accepted:
            with self.subTest(value=value):
                self.assertEqual(SAFE_LOCATION.fullmatch(value).group(0), value)

        rejected = (
            "adapter refused enroll at main.go:123",
            "adapter refused enroll at host.py:0?token=secret",
            "adapter refused enroll at host.py:123 private.example.test",
            "host_check_failed: https://private.example.test/?token=secret",
        )
        for value in rejected:
            with self.subTest(value=value):
                self.assertIsNone(SAFE_LOCATION.fullmatch(value))

    def test_patch_fails_closed_when_expected_source_shape_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            copied = Path(directory) / "main.go"
            copied.write_text("package main\n")
            with self.assertRaisesRegex(SystemExit, "Unexpected updater source"):
                patch(copied)


if __name__ == "__main__":
    unittest.main()
