"""Select immutable build inputs only. No VCS, environment, caches or runtime storage."""

import argparse
import hashlib
import json
from pathlib import Path
import re
from fixture import require

BASELINE = "53a62ffafbfa21fd1f57e6dc295cb65549abf18a"  # Signed v0.1.80, prior measurement 51890798398
ROOT_FILES = ("package.json", "pnpm-lock.yaml", "pnpm-workspace.yaml")
WEB_FILES = (
    "archive-navigation.config.ts",
    "next.config.mjs",
    "package.json",
    "playwright.config.ts",
    "postcss.config.js",
    "proxy.ts",
    "tailwind.config.ts",
    "tsconfig.json",
)
DIRS = (
    "patches",
    "packages/shared/src",
    "apps/api/app",
    "apps/api/alembic",
    "apps/api/scripts",
    *("apps/web/" + p for p in ("app", "components", "features", "lib", "pages", "public", "types")),
)
FILES = (
    *ROOT_FILES,
    "packages/shared/package.json",
    # Only named source modules may cross the storage exclusion.
    "apps/api/app/services/storage/__init__.py",
    "apps/api/app/services/storage/disk_admission.py",
    "apps/api/app/services/storage/local_storage.py",
    *("apps/web/" + p for p in WEB_FILES),
    *(
        "apps/api/" + p
        for p in ("requirements-runtime.lock", "requirements-build.lock", "pyproject.toml", "alembic.ini")
    ),
)
CHUNK_WRITER = "apps/api/app/services/storage/upload_chunk.py"
SKIP = {
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".venv",
    ".git",
    ".next",
    "coverage",
    "test-results",
    "storage",
    "backups",
}


def walk(base, path):
    require(not path.is_symlink() and path.resolve().is_relative_to(base), "unsafe source link")
    if path.is_dir():
        for child in sorted(path.iterdir()):
            name = child.name
            if (
                name in SKIP
                or name.startswith((".env", ".next-", ".tmp"))
                or name.endswith(
                    (".log", ".db", ".sqlite", ".pyc", ".pyo", ".pem", ".key", ".tsbuildinfo", ".egg-info")
                )
            ):
                continue
            yield from walk(base, child)
    else:
        require(path.is_file(), "missing input: " + path.relative_to(base).as_posix())
        yield path


def fingerprint(src, stage=None):
    src = Path(src).resolve(strict=True)
    if stage is not None:
        require(not stage.resolve().is_relative_to(src), "staging must be external to the source")
        stage.mkdir(exist_ok=False)
    manifest = {}
    # The pinned baseline predates the shared upload writer. Keep its input
    # digest unchanged, but fail before build for an incomplete newer source.
    storage = (src / CHUNK_WRITER).parent
    require(storage.resolve() == storage, "unsafe source link")
    writer = src / CHUNK_WRITER
    extra = (CHUNK_WRITER,) if writer.exists() or writer.is_symlink() else ()
    for item in (*FILES, *extra, *DIRS):
        start = src / item
        for p in walk(src, start):
            name = p.relative_to(src).as_posix()
            contents = p.read_bytes()
            if not extra and name.startswith("apps/api/app/") and name.endswith(".py"):
                require(b"app.services.storage.upload_chunk" not in contents, "missing input: " + CHUNK_WRITER)
            manifest[name] = hashlib.sha256(contents).hexdigest()
            if stage:
                target = stage / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(contents)
    digest = hashlib.sha256(
        "".join(h + "  " + k + "\n" for k, h in sorted(manifest.items())).encode()
    ).hexdigest()
    return dict(tree_sha256=digest, files=len(manifest), manifest=manifest)


def check_identity(variant, revision, tree, expected=None):
    if variant == "baseline":
        require(revision == BASELINE, "wrong baseline")
    else:
        require(variant == "candidate", "invalid variant")
        require(
            re.fullmatch("[a-f0-9]{40}", revision) or revision == "workspace", "invalid candidate revision"
        )
        if revision in ("workspace", BASELINE):
            require(expected is not None, "candidate workspace requires a pinned source fingerprint")
    if expected is not None:
        require(tree == expected, "source does not match the pinned input")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("source", type=Path)
    p.add_argument("--out", type=Path)
    a = p.parse_args()
    result = fingerprint(a.source)
    if a.out:
        with a.out.open("x", encoding="utf-8") as out:
            json.dump(result, out, indent=2, sort_keys=True)
    print(result["tree_sha256"], result["files"])
