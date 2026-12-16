"""Only the disposable updater lab may expose enrollment refusal locations."""

import ast
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).with_name("update-lab.py")
SOURCE = ast.parse(SCRIPT.read_text())
TARGETS = [
    node
    for node in SOURCE.body
    if isinstance(node, ast.FunctionDef)
    and node.name in {"run", "enable_enrollment_refusal_location"}
]
CONTEXT = {"Path": Path, "subprocess": subprocess, "LIB": Path("/synthetic/lib")}
exec(compile(ast.Module(body=TARGETS, type_ignores=[]), str(SCRIPT), "exec"), CONTEXT)


class UpdateLabDiagnosticTests(unittest.TestCase):
    def test_fixture_patch_only_enables_sanitized_location_for_enroll(self):
        with tempfile.TemporaryDirectory() as directory:
            library = Path(directory)
            adapter = library / "host.py"
            source_adapter = SCRIPT.parents[2] / "deploy/updater/host.py"
            adapter.write_text(source_adapter.read_text())
            CONTEXT["LIB"] = library
            CONTEXT["enable_enrollment_refusal_location"]()
            result = adapter.read_text()
            self.assertIn('if locals().get("operation") == "enroll" or ', result)
            self.assertIn('req.get("inherited_adapter_lock") is True):', result)
            self.assertEqual(result.count("adapter refused {} at {}"), 1)

    def test_enroll_failure_includes_only_the_sanitized_adapter_location(self):
        with tempfile.TemporaryDirectory() as directory:
            library = Path(directory)
            command = library / "updater"
            stderr = (
                b"Updater unavailable: verify enrollment, permissions, configuration and local journal.\n"
                b"adapter refused enroll at host.py:123\n"
                b"private.example.test?token=must-not-be-logged\n"
            )
            failure = subprocess.CompletedProcess(
                [str(command), "enroll"], 1, stdout=b"", stderr=stderr
            )
            CONTEXT["LIB"] = library
            with patch.object(
                subprocess, "run", return_value=failure
            ):
                with self.assertRaisesRegex(
                    RuntimeError, r"adapter refused enroll at host\.py:123"
                ) as raised:
                    CONTEXT["run"](command, "enroll")
            self.assertNotIn("private.example.test", str(raised.exception))
            self.assertNotIn("must-not-be-logged", str(raised.exception))

    def test_other_failures_do_not_surface_stderr(self):
        with tempfile.TemporaryDirectory() as directory:
            library = Path(directory)
            failure = subprocess.CompletedProcess(
                ["docker", "inspect"],
                1,
                stdout=b"",
                stderr=b"synthetic private stderr",
            )
            CONTEXT["LIB"] = library
            with patch.object(subprocess, "run", return_value=failure):
                with self.assertRaises(RuntimeError) as raised:
                    CONTEXT["run"]("docker", "inspect")
            self.assertNotIn("synthetic private stderr", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
