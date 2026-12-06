"""Bind owned uploaded parts before the ordinary Context import pipeline runs."""
import zipfile

from app.services.context_protocol.multipart import PartsArchive, PartsError, read_header
from app.services.processing_quotas import get_settings, processing_quota
from app.services.adaptive_import.contracts import AdaptiveImportError


def _error(exc):
    return AdaptiveImportError("CONTEXT_PARTS_INVALID", str(exc), layer="archive", action="replace_source")


def bind_parts(record, archives):
    from app.services.adaptive_import.archive_sources import _artifact_path
    from app.services.adaptive_import.memory_budget import preflight_directory
    groups = {}
    try:
        for artifact in archives:
            path = _artifact_path(record, artifact)
            try:
                with path.open("rb") as raw:
                    preflight_directory(raw)
                with zipfile.ZipFile(path) as archive:
                    header = read_header(archive, processing_quota("archive_catalog_mb") * 1024**2)
            except zipfile.BadZipFile:
                continue  # Normal path reports the existing format failure.
            except AdaptiveImportError as exc:
                # This pass only groups Context parts. Keep the existing
                # per-source handling of a damaged independent archive; its
                # inspection below remains blocking for that source. Resource,
                # integrity and unsafe-directory failures must still abort.
                if exc.code != "ZIP_INVALID":
                    raise
                continue
            if header is None:
                summary = getattr(artifact, "parsed_summary", None) or {}
                if summary.get("context_parts") or summary.get("context_part_of"):
                    raise PartsError("原分包已被不同来源替换，请重新选择整组分包。")
                continue
            identity = header["set"].get("package_id")
            if not isinstance(identity, str):
                raise PartsError("Context 分包身份无效。")
            groups.setdefault(identity, []).append((header["part"], artifact))
        for group in groups.values():
            group.sort(key=lambda item: (item[0], str(item[1].id)))
            leader = group[0][1]
            members = [{"id": str(item.id), "sha256": item.sha256} for _, item in group]
            previous = leader.parsed_summary or {}
            # Never reuse a materialized source when uploaded constituents changed.
            if previous.get("context_parts") != members:
                previous = {"source_revision": int(previous.get("source_revision", 0)) + 1}
            leader.parsed_summary = {**previous, "context_parts": members}
            with open_archive(record, leader):
                pass  # Completeness and every digest before grouping/materialization.
            for _, item in group[1:]:
                item.parsed_summary = {"context_part_of": str(leader.id)}
    except (PartsError, ValueError, KeyError, TypeError, UnicodeError, zipfile.BadZipFile) as exc:
        if isinstance(exc, AdaptiveImportError):
            raise
        raise _error(exc) from exc


def open_archive(record, artifact):
    from app.services.adaptive_import.archive_sources import _artifact_path
    from app.services.adaptive_import.memory_budget import checkpoint
    # Admission and legacy single-ZIP inspection also accept lightweight
    # descriptors without persisted analysis metadata.
    members = (getattr(artifact, "parsed_summary", None) or {}).get("context_parts")
    if not members:
        return zipfile.ZipFile(_artifact_path(record, artifact))
    by_id = {str(item.id): item for item in record.artifacts if item.source_type == "adaptive_archive"}
    paths = []
    try:
        for member in members:
            item = by_id.get(member["id"])
            if item is None or item.sha256 != member["sha256"]:
                raise PartsError("Context 分包已变化，请重新选择完整的一组。")
            path = _artifact_path(record, item)
            from app.services.adaptive_import.bounded_io import file_hash
            if file_hash(path) != item.sha256:
                raise PartsError("Context 分包上传原件已变化，请重新选择完整的一组。")
            paths.append(path)
        settings = get_settings()
        return PartsArchive(paths, catalog_bytes=processing_quota("archive_catalog_mb") * 1024**2,
            entries=settings.bundle_max_entries, expanded_bytes=settings.bundle_max_expanded_bytes,
            member_bytes=settings.bundle_max_object_bytes, ratio=settings.bundle_max_compression_ratio,
            checkpoint=checkpoint)
    except (PartsError, ValueError, KeyError, TypeError, UnicodeError, zipfile.BadZipFile) as exc:
        raise _error(exc) from exc
