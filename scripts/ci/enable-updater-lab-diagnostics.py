"""Bridge only sanitized enrollment locations in the disposable updater binary."""

from pathlib import Path
import sys


IMPORT = '\t"os/exec"\n'
STDERR_ANCHOR = """\tif h.lock != nil {
\t\tcmd.ExtraFiles = []*os.File{h.lock}
\t\tcmd.Stderr = os.Stderr
\t}
"""
STDERR_REPLACEMENT = """\tvar adapterStderr bytes.Buffer
\tif op == "enroll" {
\t\tcmd.Stderr = &adapterStderr
\t}
\tif h.lock != nil {
\t\tcmd.ExtraFiles = []*os.File{h.lock}
\t\tif op != "enroll" {
\t\t\tcmd.Stderr = os.Stderr
\t\t}
\t}
"""
ERROR_ANCHOR = """\tif err := cmd.Run(); err != nil {
\t\tvar exit *exec.ExitError
"""
ERROR_REPLACEMENT = """\tif err := cmd.Run(); err != nil {
\t\tif op == "enroll" {
\t\t\tlocation := regexp.MustCompile(`(?m)^adapter refused enroll at (host|gateway_config)\\.py:[0-9]+$`).FindString(adapterStderr.String())
\t\t\tif location != "" {
\t\t\t\tfmt.Fprintln(os.Stderr, location)
\t\t\t\treturn "", errors.New("host_check_failed")
\t\t\t}
\t\t}
\t\tvar exit *exec.ExitError
"""


def patch(path: Path) -> None:
    source = path.read_text()
    if source.count('\t"regexp"\n') != 0:
        raise SystemExit("Disposable updater diagnostics are already installed.")
    if source.count(STDERR_ANCHOR) != 1 or source.count(ERROR_ANCHOR) != 1:
        raise SystemExit("Unexpected updater source; refusing diagnostic patch.")
    source = source.replace(IMPORT, IMPORT + '\t"regexp"\n', 1)
    source = source.replace(STDERR_ANCHOR, STDERR_REPLACEMENT, 1)
    source = source.replace(ERROR_ANCHOR, ERROR_REPLACEMENT, 1)
    path.write_text(source)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: enable-updater-lab-diagnostics.py COPIED_MAIN_GO")
    patch(Path(sys.argv[1]))
