"""Deterministic, isolated API capacity characterization.

This script is intentionally an operator/CI benchmark, not an application path.
It talks to the real API endpoints, samples API/worker RSS when PIDs are supplied,
and never writes benchmark output into the Web bundle or a production database.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterator
import zipfile

import httpx


SEED = 20260814
FIXTURE_VERSION = "release-d-reader-capacity-v1"
ATTACHMENT_CHUNK_BYTES = 1024 * 1024


def _attachment_chunks(content_index: int, size: int) -> Iterator[bytes]:
    """Keep the existing short-payload seed and bound even a single ZIP64 asset."""
    seed = f"{SEED}:attachment-metadata:{content_index}".encode("ascii")
    for offset in range(0, size, ATTACHMENT_CHUNK_BYTES):
        block_seed = seed if offset == 0 else seed + f":{offset}".encode("ascii")
        yield hashlib.shake_256(block_seed).digest(min(size - offset, ATTACHMENT_CHUNK_BYTES))


def fixture(messages: int, profile: str) -> tuple[bytes, dict[str, Any]]:
    rows: list[dict[str, str]] = []
    math_blocks = 0
    code_blocks = 0
    table_blocks = 0
    for index in range(messages):
        role = "Prompt" if index % 2 == 0 else "Response"
        if role == "Prompt":
            text = f"Synthetic capacity prompt {index} seed {SEED}."
        elif profile == "plain":
            text = f"Synthetic capacity response {index}.\n\nThis is a bounded paragraph for tier {messages}."
        elif profile == "math":
            text = (
                f"Formula {index}: \\(x_{{{index}}}^2 + y^2 = z^2\\).\n\n"
                "\\[\\begin{aligned} a &= b+c \\\\\n"
                "d &= \\frac{\\sqrt{n^6+n}}{n^3} \\\\\n"
                "e &= \\sum_{k=1}^{n} k^2 \\end{aligned}\\]"
            )
            math_blocks += 2
        elif profile == "mixed":
            text = (
                f"## Mixed section {index}\n\n"
                f"A paragraph with \\(x_{{{index}}}\\) and a safe link.\n\n"
                "| key | value |\n| --- | ---: |\n| row | 1 |\n\n"
                "```typescript\nconst value = 1;\n```\n\n"
                "* [ ] pending\n* [x] complete\n\n"
                "Text[^1]\n\n[^1]: Synthetic footnote."
            )
            math_blocks += 1
            code_blocks += 1
            table_blocks += 1
        elif profile == "large_message":
            text = (
                f"Large message {index}.\n\n"
                + ("bounded-large-message-payload " * 45_000 if role == "Response" else "")
            )
        else:
            raise ValueError(f"unsupported profile: {profile}")
        rows.append({"role": role, "say": text})
    body = json.dumps(
        {
            "metadata": {"title": f"Release D {profile} {messages}", "powered_by": "ChatGPT Exporter"},
            "messages": rows,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return body, {
        "fixture_version": FIXTURE_VERSION,
        "seed": SEED,
        "message_count": messages,
        "profile": profile,
        "source_bytes": len(body),
        "math_block_count": math_blocks,
        "code_block_count": code_blocks,
        "table_count": table_blocks,
        "attachment_count": 0,
    }


def write_attachment_metadata_fixture(
    path: Path,
    *,
    messages: int,
    attachment_count: int | None = None,
    attachment_bytes: int = 1024,
    unique_asset_contents: int | None = None,
    compression: str = "deflated",
) -> dict[str, Any]:
    """Write a real adaptive-import ZIP with message-to-asset references.

    The fixture is written incrementally to disk: it never assembles the
    attachment payloads or the ZIP as one in-memory ``bytes`` object. A turn
    is represented by adjacent User/Assistant messages; every User message
    receives one real archive asset reference until ``attachment_count`` is
    reached. ``unique_asset_contents`` can deliberately exercise content
    addressing and object reuse while preserving distinct attachment records.
    """
    if messages <= 0:
        raise ValueError("messages must be positive")
    if attachment_bytes <= 0:
        raise ValueError("attachment_bytes must be positive")
    user_message_count = (messages + 1) // 2
    count = user_message_count if attachment_count is None else attachment_count
    if count < 0 or count > user_message_count:
        raise ValueError("attachment_count must be between zero and the User message count")
    unique_count = count if unique_asset_contents is None else unique_asset_contents
    if count and not 1 <= unique_count <= count:
        raise ValueError("unique_asset_contents must be between one and attachment_count")
    if not count and unique_count != 0:
        raise ValueError("unique_asset_contents must be zero when attachment_count is zero")
    if compression not in {"deflated", "stored"}:
        raise ValueError("compression must be 'deflated' or 'stored'")

    path.parent.mkdir(parents=True, exist_ok=True)
    member_names = [f"assets/attachment-{index:05d}.bin" for index in range(count)]
    manifest = {
        "version": "1",
        "messages": [{"id": f"synthetic-message-{index:05d}"} for index in range(messages)],
        "assets": [{"path": name, "kind": "file"} for name in member_names],
    }
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    zip_compression = zipfile.ZIP_STORED if compression == "stored" else zipfile.ZIP_DEFLATED
    attachment_hashes = []
    markdown_bytes = 0
    with zipfile.ZipFile(
        path,
        mode="w",
        compression=zip_compression,
        compresslevel=1 if compression == "deflated" else None,
        allowZip64=True,
    ) as archive:
        with archive.open("conversation.md", mode="w") as markdown:
            for index in range(messages):
                if index % 2 == 0:
                    turn_index = index // 2
                    line = f"## User\nSynthetic prompt {turn_index}."
                    if turn_index < count:
                        line += (
                            f"\n\n[Attachment {turn_index}]"
                            f"(assets/attachment-{turn_index:05d}.bin)"
                        )
                else:
                    line = f"## Assistant\nSynthetic response {index // 2}."
                encoded = (line + "\n\n").encode("utf-8")
                markdown.write(encoded)
                markdown_bytes += len(encoded)

        # open(name, 'w') uses a stable ZIP timestamp. writestr(name, ...) uses
        # the current wall clock and made identical runs produce different ZIPs.
        with archive.open("manifest.json", mode="w") as manifest_file:
            manifest_file.write(manifest_bytes)
        for index, name in enumerate(member_names):
            digest = hashlib.sha256()
            with archive.open(name, mode="w", force_zip64=attachment_bytes * 1.05 > zipfile.ZIP64_LIMIT) as member:
                for chunk in _attachment_chunks(index % unique_count, attachment_bytes):
                    member.write(chunk)
                    digest.update(chunk)
            attachment_hashes.append(digest.hexdigest())

    with path.open("rb") as source:
        source_sha256 = hashlib.file_digest(source, "sha256").hexdigest()
    return {
        "fixture_version": FIXTURE_VERSION,
        "seed": SEED,
        "profile": "attachment_metadata",
        "message_count": messages,
        "turn_count": user_message_count,
        "attachment_count": count,
        "unique_asset_content_count": unique_count,
        "attachment_bytes_each": attachment_bytes,
        "attachment_payload_bytes": count * attachment_bytes,
        "attachment_hashes": attachment_hashes,
        "expected_attachment_reference_count": count,
        "source_bytes": path.stat().st_size,
        "source_sha256": source_sha256,
        "markdown_bytes": markdown_bytes,
        "manifest_bytes": len(manifest_bytes),
        "compression": compression,
        "zip64": (
            archive.start_dir > zipfile.ZIP64_LIMIT
            or (count > 0 and attachment_bytes * 1.05 > zipfile.ZIP64_LIMIT)
            or count + 2 > zipfile.ZIP_FILECOUNT_LIMIT
        ),
    }


def rss_bytes(pid: str | None) -> int | None:
    if not pid or os.name == "nt":
        return None
    try:
        status = Path(f"/proc/{int(pid)}/status").read_text(encoding="utf-8")
        line = next(line for line in status.splitlines() if line.startswith("VmRSS:"))
        return int(line.split()[1]) * 1024
    except (OSError, StopIteration, ValueError):
        return None


def tree_bytes(path: str | None) -> int:
    if not path:
        return 0
    root = Path(path)
    if not root.exists():
        return 0
    total = 0
    for item in root.rglob("*"):
        try:
            if item.is_file():
                total += item.stat().st_size
        except OSError:
            continue
    return total


class Sampler:
    def __init__(self, pids: list[str | None], roots: list[str | None]) -> None:
        self.pids = pids
        self.roots = roots
        self.samples: list[dict[str, int | float]] = []
        self.running = False
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        self.running = True
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def stop(self) -> dict[str, Any]:
        self.running = False
        if self.thread:
            self.thread.join(timeout=2)
        rss = [int(item["rss_bytes"]) for item in self.samples if item["rss_bytes"]]
        disk = [int(item["disk_bytes"]) for item in self.samples]
        return {
            "peak_rss_bytes": max(rss) if rss else None,
            "disk_before_bytes": disk[0] if disk else tree_bytes(self.roots[0] if self.roots else None),
            "disk_peak_bytes": max(disk) if disk else None,
            "sample_count": len(self.samples),
        }

    def _run(self) -> None:
        while self.running:
            rss_values = [rss_bytes(pid) or 0 for pid in self.pids]
            self.samples.append({
                "at": time.monotonic(),
                "rss_bytes": sum(rss_values),
                "disk_bytes": sum(tree_bytes(root) for root in self.roots),
            })
            time.sleep(0.05)


def timed(label: str, fn: Callable[[], Any], sampler: Sampler) -> tuple[Any, dict[str, Any]]:
    sampler.start()
    started = time.perf_counter()
    try:
        value = fn()
    finally:
        sample = sampler.stop()
    sample.update({"operation": label, "elapsed_ms": round((time.perf_counter() - started) * 1000, 2)})
    return value, sample


_STOPPED = frozenset({
    "FAILED", "ANALYSIS_FAILED", "CANCELED", "CANCELLED", "ABORTED", "EXPIRED",
    "PAUSED", "RESOURCE_PAUSED", "WAITING_RESOURCES", "NEEDS_GROUPING", "RESOLVING",
})
_PUBLIC_FAILURES = frozenset({
    "ACCOUNT_STORAGE_EXCEEDED", "STORAGE_POLICY_CHANGED", "IMPORT_STORAGE_FULL",
    "UPLOAD_MEMORY_PRESSURE", "UPLOAD_QUEUE_FULL", "UPLOAD_QUEUE_TIMEOUT",
    "IMPORT_RESOURCE_WAIT_EXPIRED", "IMPORT_WORKSPACE_EXCEEDED", "SMALL_IMPORT_BUDGET_EXCEEDED",
    "ZIP_ENTRY_LIMIT", "ZIP_EXPANDED_LIMIT", "ZIP_METADATA_LIMIT", "ZIP_MEMBER_TOO_LARGE",
    "ZIP_COMPRESSION_UNSAFE", "ZIP_INVALID", "ZIP_MANIFEST_INVALID", "ZIP_PATH_UNSAFE",
    "IMPORT_MESSAGE_TOO_LARGE", "IMPORT_ATTACHMENT_TOO_LARGE",
})


def _check_progress(payload: dict[str, Any], failure: set[str] | None = None) -> None:
    """Stop this sample at its first failure. Never print arbitrary errors or identifiers."""
    states = (str(payload.get(k, "")).upper() for k in ("state", "status", "phase"))
    stopped = next((value for value in states if value in _STOPPED), None)
    reason = payload.get("failure")
    waiting = payload.get("resource_wait")
    if stopped or reason or waiting or (failure and payload.get("status") in failure):
        for code in (reason.get("code") if isinstance(reason, dict) else None,
                     waiting.get("reason") if isinstance(waiting, dict) else None,
                     payload.get("error_message")):
            if isinstance(code, str) and code in _PUBLIC_FAILURES:
                raise RuntimeError(code)
        raise RuntimeError(stopped or "FAILED")
    if (payload.get("attempt_count") or 0) > 1:
        raise RuntimeError("RETRIED")


def wait_for(
    client: httpx.Client, url: str, terminal: set[str], failure: set[str], *, timeout: int = 1800,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(url)
        response.raise_for_status()
        payload = response.json()
        _check_progress(payload, failure)
        if payload.get("status") in terminal:
            return payload
        time.sleep(0.25)
    raise TimeoutError("Timed out waiting for the benchmark task.")


def wait_for_adaptive_preview(client: httpx.Client, import_id: str, *, timeout: int = 1800) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(f"/api/adaptive-import/sessions/{import_id}")
        response.raise_for_status()
        payload = response.json()
        _check_progress(payload)
        if payload.get("state") == "READY":
            return payload
        time.sleep(0.25)
    raise TimeoutError("Timed out waiting for the benchmark import preview.")


def run(args: argparse.Namespace) -> dict[str, Any]:
    with httpx.Client(base_url=args.base_url.rstrip("/"), timeout=args.timeout_seconds) as client:
        return _run(args, client)


def _run(args: argparse.Namespace, client: httpx.Client) -> dict[str, Any]:
    pids = [args.api_pid, args.worker_pid]
    roots = [args.import_root, args.export_root, args.offline_root]
    result: dict[str, Any] = {"operations": []}
    fixture_path: Path | None = None
    body: bytes | None = None
    if args.profile == "attachment_metadata":
        args.fixture_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            prefix="chat-reader-attachment-benchmark-",
            suffix=".zip",
            dir=args.fixture_dir,
            delete=False,
        ) as temporary:
            fixture_path = Path(temporary.name)
        try:
            spec = write_attachment_metadata_fixture(
                fixture_path,
                messages=args.messages,
                attachment_count=args.attachments,
                attachment_bytes=args.attachment_bytes,
                unique_asset_contents=args.unique_asset_contents,
                compression=args.attachment_compression,
            )
        except BaseException:
            fixture_path.unlink(missing_ok=True)
            raise
        result["fixture"] = spec
        input_bytes = fixture_path.stat().st_size
    else:
        body, spec = fixture(args.messages, args.profile)
        result["fixture"] = spec
        input_bytes = len(body)

    def preview() -> dict[str, Any]:
        if fixture_path is not None:
            with fixture_path.open("rb") as source:
                response = client.post(
                    "/api/adaptive-import/sessions",
                    files={"files": (f"release-d-{args.profile}-{args.messages}.zip", source, "application/zip")},
                )
        else:
            response = client.post(
                "/api/imports/preview",
                files={"files": (f"release-d-{args.profile}-{args.messages}.json", body, "application/json")},
            )
        response.raise_for_status()
        return response.json()

    try:
        preview_payload, preview_metric = timed("import_preview", preview, Sampler(pids, roots))
    finally:
        if fixture_path is not None:
            fixture_path.unlink(missing_ok=True)
    result["operations"].append({
        **preview_metric,
        "input_bytes": input_bytes,
    })
    import_id = preview_payload["import_id"]
    if fixture_path is not None:
        _, analysis_metric = timed(
            "import_analysis",
            lambda: wait_for_adaptive_preview(client, import_id, timeout=args.timeout_seconds),
            Sampler(pids, roots),
        )
        result["operations"].append(analysis_metric)

    def commit() -> dict[str, Any]:
        response = client.post(f"/api/imports/{import_id}/commit")
        response.raise_for_status()
        return wait_for(
            client, f"/api/imports/{import_id}/status", {"committed", "failed"}, {"failed"},
            timeout=args.timeout_seconds,
        )

    status, commit_metric = timed("import_commit", commit, Sampler(pids, roots))
    result["operations"].append(commit_metric)
    conversation_id = status["conversation_ids"][0]
    result["conversation_id"] = conversation_id

    if fixture_path is not None:
        def verify_attachments() -> dict[str, int]:
            conversation_response = client.get(f"/api/conversations/{conversation_id}")
            conversation_response.raise_for_status()
            conversation = conversation_response.json()
            expected_turns = (spec["message_count"] + 1) // 2
            if (
                int(conversation.get("message_count") or 0) != spec["message_count"]
                or int(conversation.get("turn_count") or 0) != expected_turns
            ):
                raise RuntimeError(
                    f"Canonical conversation mismatch: expected {spec['message_count']} messages/"
                    f"{expected_turns} turns, received {conversation.get('message_count')}/"
                    f"{conversation.get('turn_count')}."
                )
            response = client.get(f"/api/conversations/{conversation_id}/attachments")
            response.raise_for_status()
            items = response.json()["items"]
            expected: dict[tuple[str, int], int] = {}
            for digest in spec["attachment_hashes"]:
                key = (digest, spec["attachment_bytes_each"])
                expected[key] = expected.get(key, 0) + 1
            actual: dict[tuple[str, int], int] = {}
            occurrence_count = 0
            for item in items:
                asset = item.get("asset_object")
                if not isinstance(asset, dict):
                    raise RuntimeError("Imported attachment has no canonical asset object.")
                key = (str(asset.get("sha256") or ""), int(asset.get("byte_size") or 0))
                actual[key] = actual.get(key, 0) + 1
                occurrence_count += int(item.get("current_occurrence_count") or 0)
            if actual != expected:
                raise RuntimeError(
                    f"Canonical attachment metadata mismatch: expected {sum(expected.values())}, "
                    f"received {sum(actual.values())}."
                )
            if occurrence_count != spec["expected_attachment_reference_count"]:
                raise RuntimeError(
                    f"Canonical attachment reference mismatch: expected "
                    f"{spec['expected_attachment_reference_count']}, received {occurrence_count}."
                )
            return {
                "attachment_count": len(items),
                "unique_asset_object_count": len(actual),
                "current_reference_count": occurrence_count,
                "message_count": int(conversation["message_count"]),
                "turn_count": int(conversation["turn_count"]),
            }

        verified, verify_metric = timed(
            "canonical_attachment_verification",
            verify_attachments,
            Sampler(pids, roots),
        )
        result["operations"].append({**verify_metric, "integrity": verified})

    for export_name, path in (("markdown", f"/api/conversations/{conversation_id}/exports/markdown"), ("canjson", f"/api/conversations/{conversation_id}/exports/canjson?compression=gzip")):
        def download(url: str = path) -> dict[str, Any]:
            digest = hashlib.sha256()
            byte_count = 0
            with client.stream("GET", url) as response:
                response.raise_for_status()
                for chunk in response.iter_bytes():
                    byte_count += len(chunk)
                    digest.update(chunk)
            if not byte_count:
                raise RuntimeError("The conversation export was empty.")
            return {"artifact_bytes": byte_count, "artifact_sha256": digest.hexdigest()}

        artifact, export_metric = timed(f"conversation_export_{export_name}", download, Sampler(pids, roots))
        result["operations"].append({**export_metric, **artifact})

    if args.system_archive:
        def system_export() -> dict[str, Any]:
            response = client.post("/api/system/archive/exports", json={"include_archived": True})
            response.raise_for_status()
            task = response.json()
            return wait_for(
                client, f"/api/tasks/{task['job_id']}", {"committed", "failed"}, {"failed"},
                timeout=args.timeout_seconds,
            )

        task, archive_metric = timed("system_archive_export", system_export, Sampler(pids, roots))
        result["operations"].append(archive_metric)
        archive = task.get("result", {})
        download_url = archive.get("download_url")
        if not isinstance(download_url, str) or not download_url:
            raise RuntimeError("Completed system archive task did not provide a download.")
        if archive.get("missing_attachments"):
            raise RuntimeError("System archive did not include all fixture attachments.")
        archive_path = args.output.with_suffix(".cr")
        digest = hashlib.sha256()
        with tempfile.TemporaryDirectory(dir=archive_path.parent) as staging:
            temporary_path = Path(staging) / "system.cr"
            with client.stream("GET", download_url) as response:
                response.raise_for_status()
                with temporary_path.open("wb") as output:
                    for chunk in response.iter_bytes():
                        output.write(chunk)
                        digest.update(chunk)
            if not temporary_path.stat().st_size or temporary_path.stat().st_size != archive.get("byte_size"):
                raise RuntimeError("System archive download size did not match the completed task.")
            with zipfile.ZipFile(temporary_path) as package:
                manifest = json.loads(package.read("manifest.json"))
            if manifest.get("format") != "chat-reader-system-archive" or manifest.get("version") != 6:
                raise RuntimeError("Expected a current system migration archive.")
            temporary_path.replace(archive_path)
        result["system_archive"] = {
            "version": manifest["version"], "counts": archive["counts"],
            "byte_size": archive["byte_size"], "sha256": digest.hexdigest(),
        }

    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default=os.getenv("BENCHMARK_BASE_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--messages", type=int, required=True)
    parser.add_argument("--timeout-seconds", type=int, default=1800, help="Per HTTP operation and per task wait")
    parser.add_argument(
        "--profile",
        choices=["plain", "math", "mixed", "large_message", "attachment_metadata"],
        default="plain",
    )
    parser.add_argument("--attachments", type=int)
    parser.add_argument("--attachment-bytes", type=int, default=1024)
    parser.add_argument("--unique-asset-contents", type=int)
    parser.add_argument("--attachment-compression", choices=["deflated", "stored"], default="deflated")
    parser.add_argument("--fixture-dir", type=Path, default=Path(os.getenv("BENCHMARK_FIXTURE_DIR", tempfile.gettempdir())))
    parser.add_argument("--api-pid", default=os.getenv("BENCHMARK_API_PID"))
    parser.add_argument("--worker-pid", default=os.getenv("BENCHMARK_WORKER_PID"))
    parser.add_argument("--import-root", default=os.getenv("IMPORT_STORAGE_DIR"))
    parser.add_argument("--export-root", default=os.getenv("EXPORT_STORAGE_DIR"))
    parser.add_argument("--offline-root", default=os.getenv("OFFLINE_STORAGE_DIR"))
    parser.add_argument("--system-archive", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--fixture-output", type=Path)
    args = parser.parse_args()
    if args.messages <= 0:
        parser.error("--messages must be positive")
    if args.timeout_seconds <= 0:
        parser.error("--timeout-seconds must be positive")
    if args.attachments is not None and args.attachments < 0:
        parser.error("--attachments must not be negative")
    if args.attachment_bytes <= 0:
        parser.error("--attachment-bytes must be positive")
    if args.unique_asset_contents is not None and args.unique_asset_contents < 0:
        parser.error("--unique-asset-contents must not be negative")
    if args.fixture_output:
        if args.profile == "attachment_metadata":
            spec = write_attachment_metadata_fixture(
                args.fixture_output,
                messages=args.messages,
                attachment_count=args.attachments,
                attachment_bytes=args.attachment_bytes,
                unique_asset_contents=args.unique_asset_contents,
                compression=args.attachment_compression,
            )
        else:
            body, spec = fixture(args.messages, args.profile)
            args.fixture_output.parent.mkdir(parents=True, exist_ok=True)
            args.fixture_output.write_bytes(body)
        print(json.dumps(spec, sort_keys=True))
        return
    if args.output is None:
        parser.error("--output is required unless --fixture-output is used")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(run(args), ensure_ascii=False, indent=2), encoding="utf-8")
    print(args.output)


if __name__ == "__main__":
    main()
