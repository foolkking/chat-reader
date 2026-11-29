import os
from pathlib import Path
import subprocess
import unittest


SCRIPT = Path(__file__).with_name("pull-rehearsal-engine.sh")
PIN = "docker:27-dind@sha256:aa3df78ecf320f5fafdce71c659f1629e96e9de0968305fe1de670e0ca9176ce"
PRIMARY = f"public.ecr.aws/docker/library/{PIN}"
FALLBACK = f"docker.io/library/{PIN}"
BASH = "C:/Program Files/Git/bin/bash.exe" if os.name == "nt" else "bash"
HARNESS = """
timeout() {
  [[ "$1 $2" == '--kill-after=10s 120s' ]] || return 90
  shift 2
  "$@"
}
docker() {
  case "$1" in
    pull)
      [[ "$2 $3" == '--platform linux/amd64' ]] || return 91
      echo "pull $4" >&2
      [[ "$4" == "$AVAILABLE" ]] ;;
    image)
      [[ "$2" == inspect && "$5" == "$AVAILABLE" ]] || return 92
      echo "$ARCH" ;;
    *) return 93 ;;
  esac
}
source "$1"
"""


class RehearsalEngineTest(unittest.TestCase):
    def test_registry_failover_preserves_digest_and_platform(self):
        cases = (
            (PRIMARY, "linux/amd64", [PRIMARY], PRIMARY),
            (FALLBACK, "linux/amd64", [PRIMARY, FALLBACK], FALLBACK),
            ("", "linux/amd64", [PRIMARY, FALLBACK], None),
            (PRIMARY, "linux/arm64", [PRIMARY], None),
        )
        for available, arch, pulls, selected in cases:
            with self.subTest(available=available, arch=arch):
                run = subprocess.run(
                    [BASH, "-c", HARNESS, "fixture", SCRIPT.resolve().as_posix()],
                    env={**os.environ, "AVAILABLE": available, "ARCH": arch},
                    capture_output=True, text=True, timeout=10,
                )
                observed = [line.removeprefix("pull ") for line in run.stderr.splitlines()
                            if line.startswith("pull ")]
                self.assertEqual(observed, pulls)
                self.assertEqual(run.returncode == 0, selected is not None)
                self.assertEqual(run.stdout.strip(), selected or "")
