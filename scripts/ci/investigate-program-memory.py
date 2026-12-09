"""DIAGNOSTIC-ONLY overlay for the disposable CI engine. No changes to admission or test results."""
import ast
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys

base, dest, lab = sys.argv[1:]
assert base == "10a2431803ecf62abb3bbb4aa8e0c40c2d609499"
assert re.fullmatch(r"cr-update-lab-\d+-\d+",lab)
assert os.environ["GITHUB_REF"] == "refs/heads/codex/reader-domain-audit-lab-1209"
assert os.environ["GITHUB_ACTIONS"] == "true"
dest = Path(dest)
assert dest.resolve().is_relative_to(Path(os.environ["RUNNER_TEMP"]).resolve()) and not dest.exists()
def run(*cmd): return subprocess.check_output(cmd)

def instrument(name, expected, edits):
    rel = "app/services/" + name
    file = "apps/api/" + rel
    # The checkout is intentionally shallow. These blob IDs were independently
    # read from the exact v0.1.40 tag; also compare the bytes inside its archive.
    assert run("git", "rev-parse","HEAD:"+file).decode().strip()==expected
    raw = run("git","show","HEAD:"+file)
    assert hashlib.sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()==expected
    # Prove the derivative actually starts from the matching files inside the immutable CI image.
    listed = run("docker","exec",lab,"docker","run","--rm","--pull=never","--network=none","--read-only","--cap-drop=ALL",
                 "--entrypoint","sha256sum","chat-reader-api:"+base,"/app/"+rel).decode().split()
    assert listed == [hashlib.sha256(raw).hexdigest(),"/app/"+rel]
    data = raw.decode()
    for old, new in edits:
        assert data.count(old)==1, (file,"instrumentation anchor")
        data=data.replace(old,new)
    ast.parse(data)
    p=dest/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(data)

# Only numerical working-set measurements and an explicit list of product function names.
helper = '''
def _lab_memory(event, *values):
    import sys
    from app.core.memory import process_resident_memory_bytes, effective_total_memory_bytes
    names = {"iter_import_draft","_admitted_draft_lines","indexed_drafts","bounded_unit_admission",
             "import_analysis_admission","require_analysis_memory_headroom","_memory_is_available","_memory_pressure_error",
             "checkpoint","bounded_analysis_admission_sync","persistable_iterator","iter_stream_draft"}
    seen = []
    f = sys._getframe(1)
    for _ in range(32):
        if f is None: break
        if f.f_code.co_name in names: seen.append(f.f_code.co_name)
        f = f.f_back
    numbers = [int(i) if type(i) is int else -1 for i in (*values,process_resident_memory_bytes(),effective_total_memory_bytes())]
    print("LABMEM",event,*(str(x) for x in numbers),"via",",".join(seen) or "none",flush=True)
'''
instrument("uploads.py","9ab611ff12d557fb92c7b9aaa7b4ebc7b9dd0d29",[
    ("def _memory_is_available(required_bytes:",helper+"\n\ndef _memory_is_available(required_bytes:"),
    ("    return available is not None and available >= required_bytes",
     '    _lab_memory("admission", available, required_bytes)\n    return available is not None and available >= required_bytes'),
    ('def _memory_pressure_error() -> UploadLimitError:\n','def _memory_pressure_error() -> UploadLimitError:\n    _lab_memory("refused", available_memory_bytes())\n'),
])
instrument("import_pipeline/draft_store.py","0e8b3e584d32fd15292eec55b67c428883a15263",[
    ("        if available is not None and available < required:",
     '        uploads._lab_memory("selector", available, required, path.stat().st_size, sum(int(a.byte_size or 0) for a in record.artifacts))\n        if available is not None and available < required:'),
    ("            except NotUnitCompatible:\n","            except NotUnitCompatible:\n                uploads._lab_memory(\"incompatible\")\n"),
])
instrument("adaptive_import/memory_budget.py","1fe0d10feefb1613c302c6bd9b73de7e5606f45c",[
    ("        if available is None or resident is None or available < self.reserve_bytes:\n",
     '        if available is None or resident is None or available < self.reserve_bytes:\n            uploads._lab_memory("checkpoint", available, self.reserve_bytes, self.baseline_rss, resident)\n'),
])
