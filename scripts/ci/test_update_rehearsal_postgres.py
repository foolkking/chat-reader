"""Pinned PostgreSQL mirror fallback must preserve platform and digest."""

import os
from pathlib import Path
import subprocess
import unittest


SCRIPT = Path(__file__).with_name("pull-rehearsal-postgres.sh")
PIN = "sha256:721873c34ceb9f8d8fc265984940dc982404c105f19ad51be9fdc5970a6080ea"
PRIMARY = f"public.ecr.aws/docker/library/postgres:16-alpine@{PIN}"
FALLBACK = f"docker.io/library/postgres:16-alpine@{PIN}"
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
    tag)
      [[ "$2 $3" == "$AVAILABLE postgres:16-alpine" ]] || return 93
      echo "tag $2 $3" >&2 ;;
    *) return 94 ;;
  esac
}
source "$1"
"""


class RehearsalPostgresTest(unittest.TestCase):
    def test_primary_and_mirror_keep_the_exact_pin_and_amd64_platform(self):
        cases = (
            (PRIMARY, "linux/amd64", [PRIMARY], PRIMARY),
            (FALLBACK, "linux/amd64", [PRIMARY, FALLBACK], FALLBACK),
        )
        for available, arch, pulls, selected in cases:
            with self.subTest(available=available):
                result = subprocess.run(
                    [BASH, "-c", HARNESS, "fixture", SCRIPT.resolve().as_posix()],
                    env={**os.environ, "AVAILABLE": available, "ARCH": arch},
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                observed = [
                    line.removeprefix("pull ")
                    for line in result.stderr.splitlines()
                    if line.startswith("pull ")
                ]
                self.assertEqual(observed, pulls)
                self.assertEqual(result.returncode, 0)
                self.assertIn(f"tag {selected} postgres:16-alpine", result.stderr)

    def test_missing_mirrors_or_wrong_platform_fail_closed(self):
        cases = (
            ("", "linux/amd64", [PRIMARY, FALLBACK]),
            (PRIMARY, "linux/arm64", [PRIMARY]),
        )
        for available, arch, pulls in cases:
            with self.subTest(available=available, arch=arch):
                result = subprocess.run(
                    [BASH, "-c", HARNESS, "fixture", SCRIPT.resolve().as_posix()],
                    env={**os.environ, "AVAILABLE": available, "ARCH": arch},
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                observed = [
                    line.removeprefix("pull ")
                    for line in result.stderr.splitlines()
                    if line.startswith("pull ")
                ]
                self.assertEqual(observed, pulls)
                self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
