"""Server-owned selection order, independent of filenames and ORM row order."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256

from app.models.import_record import ImportRecord
from app.models.source_artifact import SourceArtifact


_sources: ContextVar[tuple[ImportRecord, dict[str, SourceArtifact], str, str] | None] = ContextVar(
    "import_source_index", default=None,
)


def sources_by_id(record: ImportRecord) -> dict[str, SourceArtifact]:
    current = _sources.get()
    if current is not None and current[0] is record:
        return current[1]
    return {str(item.id): item for item in record.artifacts}


def preview_fingerprint(record: ImportRecord) -> str:
    """Bind every group to the entire selection without copying it into each preview."""
    value = record.source_fingerprint
    if not value or len(value) <= 64:
        return value
    current = _sources.get()
    if current is not None and current[0] is record and current[2] == value:
        return current[3]
    return "sha256:" + sha256(value.encode("utf-8")).hexdigest()


@contextmanager
def indexed_sources(record: ImportRecord):
    """Reuse one metadata lookup only while the session's source set is fixed."""
    token = _sources.set((record, sources_by_id(record), record.source_fingerprint, preview_fingerprint(record)))
    try:
        yield
    finally:
        _sources.reset(token)


def remember_source(record: ImportRecord, artifact_id) -> None:
    summary = dict(record.analysis_summary or {})
    order = list(summary.get("source_order") or [])
    key = str(artifact_id)
    if key not in order:
        order.append(key)
    summary["source_order"] = order
    record.analysis_summary = summary


class ImportOrder:
    def __init__(self, record: ImportRecord):
        artifacts = list(record.artifacts)
        originals = [item for item in artifacts if item.source_type != "adaptive_archive_document"]
        original_ids = {str(item.id) for item in originals}
        saved = (record.analysis_summary or {}).get("source_order")
        selected = [key for key in saved if isinstance(key, str) and key in original_ids] if isinstance(saved, list) else []
        selected = list(dict.fromkeys(selected))
        known = set(selected)
        self.basis = "selection" if original_ids and original_ids == known else "legacy"
        # Old sessions have no selection receipt. Stabilize their current
        # source order without claiming to recover the user's original intent.
        missing = (item for item in originals if str(item.id) not in known)
        for item in sorted(missing, key=lambda item: (
            str(getattr(item, "created_at", "") or ""), item.filename.casefold(), str(item.id),
        )):
            selected.append(str(item.id))
        ranks = {key: index for index, key in enumerate(selected)}
        self.keys = {}
        for item in artifacts:
            summary = item.parsed_summary or {}
            parent = str(summary.get("archive_artifact_id")) if item.source_type == "adaptive_archive_document" else str(item.id)
            member_order = summary.get("source_member_order", 0)
            member_order = member_order if isinstance(member_order, int) and member_order >= 0 else 0
            self.keys[str(item.id)] = (
                ranks.get(parent, len(ranks)),
                member_order if item.source_type == "adaptive_archive_document" else -1,
                item.filename.casefold() if parent not in ranks or "source_member_order" not in summary else "",
                str(item.id),
            )

    def artifact(self, item):
        return self.keys[str(item.id)]

    def group(self, group):
        return min((self.keys[key] for key in map(str, group.artifact_ids) if key in self.keys),
                   default=(len(self.keys), 0, group.display_name.casefold(), str(group.id)))


def ordered_artifacts(record: ImportRecord):
    return sorted(record.artifacts, key=ImportOrder(record).artifact)


def ordered_groups(record: ImportRecord, groups=None):
    selected = record.input_groups if groups is None else groups
    if isinstance(selected, (list, tuple)) and len(selected) < 2:
        return list(selected)
    return sorted(selected, key=ImportOrder(record).group)


def ordered_families(record: ImportRecord):
    order = ImportOrder(record)
    return sorted(record.structure_families, key=lambda family: min(
        (order.group(group) for group in family.groups),
        default=(len(order.keys), 0, family.display_name.casefold(), str(family.id)),
    ))
