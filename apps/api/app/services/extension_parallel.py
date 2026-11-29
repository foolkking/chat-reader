"""Conservative, optional eligibility for two independently fenced plugin imports.

The receipt binding is generated after verifying the entire upload checksum. An
unknown/legacy package stays eligible for normal serial processing. Hints are
not parsing, authorization, append decisions, or a substitute for runtime RSS
and reserve checks. No dependency on package parsers in the idle supervisor.
"""
from pathlib import Path
import re
import uuid
import zipfile

from sqlalchemy import select

from app.core.memory import available_memory_bytes, effective_total_memory_bytes
from app.models.import_record import ImportRecord
from app.models.reader_extension import ExtensionSource

MIB = 1024**2
MAX_FILE = 512 * 1024
MAX_EXPANDED = MIB
# The bounded parser already uses a 128 MiB reserve and 64 MiB workspace.
# Include two (interpreter + workspace) allowances even at the first tick.
MIN_AVAILABLE = (128 + 2 * (96 + 64)) * MIB


def prove(path: Path):
    from app.services.adaptive_import.reader_package import package_header

    try:
        if path.stat().st_size > MAX_FILE:
            return None
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
            if (
                not 2 <= len(members) <= 128
                or sum(i.file_size for i in members) > MAX_EXPANDED
            ):
                return None
            if len({i.filename for i in members}) != len(members) or any(
                i.flag_bits & 1 for i in members
            ):
                return None
            if archive.getinfo("manifest.json").file_size > 16384:
                return None
            head = package_header(archive)
            return (
                {
                    "source": head["source_id"],
                    "assets": sorted({a["root"] for a in head["assets"]}),
                }
                if not head["partial"]
                else None
            )
    except (
        OSError,
        KeyError,
        ValueError,
        RuntimeError,
        NotImplementedError,
        zipfile.BadZipFile,
    ):
        return None


def has_headroom():
    available, total = available_memory_bytes(), effective_total_memory_bytes()
    return (
        total is not None
        and total >= 640 * MIB
        and available is not None
        and available >= MIN_AVAILABLE
    )


def signature(db, kind, task):
    if kind == "job":
        if task.job_type != "adaptive_import_analysis" or (task.payload or {}).get(
            "operation"
        ):
            return None
        try:
            iid = uuid.UUID(str((task.payload or {}).get("import_id")))
        except ValueError:
            return None
        record = db.get(ImportRecord, iid)
    else:
        record = task
    if record is None:
        return None
    summary = record.analysis_summary
    if not isinstance(summary, dict):
        return None
    binding = summary.get("extension_transfer")
    if not isinstance(binding, dict):
        return None
    proof = summary.get("bounded_plugin_source")
    if (not isinstance(proof, dict) or not isinstance(proof.get("assets"), list)
            or len(proof["assets"]) > 128
            or any(not isinstance(item, str) for item in proof["assets"])):
        return None
    source = proof.get("source")
    if not (
        summary.get("extension_device")
        and binding.get("accepted") is True
        and record.owner_user_id
        and 0 < record.total_bytes <= MAX_FILE
        and not summary.get("append_only")
        and isinstance(source, str)
        and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", source)
    ):
        return None
    key = "chatgpt:" + source
    target = db.scalar(
        select(ExtensionSource.conversation_id).where(
            ExtensionSource.owner_user_id == record.owner_user_id,
            ExtensionSource.source_key == key,
        )
    )
    return record.id, record.owner_user_id, source, target, frozenset(proof["assets"])


def independent(left, right):
    return bool(
        left
        and right
        and left[0] != right[0]
        and left[1:3] != right[1:3]
        and left[4].isdisjoint(right[4])
        and (left[3] is None or right[3] is None or left[3] != right[3])
    )
