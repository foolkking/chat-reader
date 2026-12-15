"""Streaming Context content partitioning; compressed ZIP size is verified last."""
from __future__ import annotations

import hashlib
import io
import json
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path

from app.services.context_protocol.multipart import FORMAT, HEADER
from app.services.processing_quotas import get_settings, processing_quota
from app.services.execution_control import execution_checkpoint
from app.services.exporting.context_package import ContextPackageError


@dataclass
class Piece:
    path: str
    source: Path | bytes
    offset: int
    size: int
    entry: str = ""
    sha256: str = ""
    compressed: int = 0

    def chunks(self):
        with (io.BytesIO(self.source) if isinstance(self.source, bytes) else self.source.open("rb")) as stream:
            stream.seek(self.offset)
            left = self.size
            while left:
                execution_checkpoint()
                chunk = stream.read(min(left, 64 * 1024))
                if not chunk:
                    raise ContextPackageError("CONTEXT_EXPORT_INTEGRITY")
                left -= len(chunk)
                yield chunk

    def measure(self):
        compressor, digest = zlib.compressobj(6, zlib.DEFLATED, -15), hashlib.sha256()
        self.compressed = 0
        for chunk in self.chunks():
            digest.update(chunk)
            self.compressed += len(compressor.compress(chunk))
        self.compressed += len(compressor.flush())
        self.sha256 = digest.hexdigest()


def _raw_pieces(path, target):
    """Prefer complete turns; fall back to complete message records, never text slicing."""
    start, end, turn, group = 0, 0, None, []

    def pack(items):
        begin, stop = items[0][0], items[0][0]
        for offset, length in items:
            if stop > begin and offset + length - begin > target:
                yield Piece("conversation.canjsonl", path, begin, stop - begin)
                begin = offset
            stop = offset + length
        if stop > begin:
            yield Piece("conversation.canjsonl", path, begin, stop - begin)

    # Line budgets are the existing canonical policy, not a second hidden cap.
    with path.open("rb") as stream:
        while raw := stream.readline(get_settings().canjson_max_line_bytes + 1):
            execution_checkpoint()
            if len(raw) > get_settings().canjson_max_line_bytes:
                raise ContextPackageError("CONTEXT_EXPORT_LIMIT")
            row = json.loads(raw)
            current = row.get("turn_index") if row.get("record_type") == "message" else turn
            if group and current != turn:
                # A whole turn that fits the target stays together.
                if end - start <= target:
                    yield Piece("conversation.canjsonl", path, start, end - start)
                else:
                    yield from pack(group)
                start, group = end, []
            group.append((end, len(raw)))
            end += len(raw)
            turn = current
            # Non-message metadata can be arbitrarily long; flush only at records.
            if end - start >= target and row.get("record_type") not in {"message", "attachment_ref"}:
                yield from pack(group)
                start, group = end, []
        if group:
            yield from pack(group) if end - start > target else [Piece("conversation.canjsonl", path, start, end - start)]


def _records(piece):
    """Last resort for an oversized turn: retain complete JSONL records."""
    result = []
    with piece.source.open("rb") as source:
        source.seek(piece.offset)
        offset, end = piece.offset, piece.offset + piece.size
        while offset < end:
            raw = source.readline(min(end - offset, get_settings().canjson_max_line_bytes) + 1)
            if not raw or offset + len(raw) > end or len(raw) > get_settings().canjson_max_line_bytes:
                raise ContextPackageError("CONTEXT_EXPORT_INTEGRITY")
            child = Piece(piece.path, piece.source, offset, len(raw))
            child.measure()
            result.append(child)
            offset += len(raw)
    return result


def write_parts(manifest, members, *, maximum, directory, stem, cleanup_paths, progress=None):
    """Return None when the normal single package fits, otherwise private part paths.

    Every final byte, including duplicated indexes and ZIP central directories,
    counts. Files are never truncated/omitted in response to a size failure.
    """
    pieces = []
    for name, source in members.items():
        size = len(source) if isinstance(source, bytes) else source.stat().st_size
        if name == "conversation.canjsonl":
            pieces.extend(_raw_pieces(source, maximum))
        else:
            pieces.append(Piece(name, source, 0, size))
    for index, piece in enumerate(pieces, 1):
        piece.entry = f"raw/{index:06d}.canjsonl" if piece.path == "conversation.canjsonl" else piece.path
        piece.measure()
        if progress:
            progress("planning_parts", min(80, 55 + index * 25 // max(len(pieces), 1)), index, len(pieces))
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    # Conservative bound: the normal ZIP has fewer headers than the raw pieces.
    bound = sum(p.compressed + 200 + 2 * len(p.entry.encode()) for p in pieces) + len(manifest_bytes) + 512
    if bound <= maximum:
        return None

    bins = [pieces]
    while True:
        for index, piece in enumerate((piece for rows in bins for piece in rows), 1):
            piece.entry = f"raw/{index:06d}.canjsonl" if piece.path == "conversation.canjsonl" else piece.path
        names = [f"{stem}.part-{i:03d}-of-{len(bins):03d}.context.zip" for i in range(1, len(bins) + 1)]
        descriptor = {"package_id": manifest["package_id"], "parts": names, "package": manifest,
            "pieces": [{"path": p.path, "entry": p.entry, "part": i, "offset": p.offset,
                        "size": p.size, "sha256": p.sha256} for i, rows in enumerate(bins, 1) for p in rows]}
        readme = ("# Context 分包 / Context package parts\n\n"
            f"共 {len(bins)} 包。每包可独立解压；全部分包合起来才是本次完整导出。\n"
            "先读取 context-part.json 的 set.package 和 set.pieces：它们记录消息片段顺序、附件位置与校验值。"
            "raw/*.canjsonl 按清单 offset 顺序组成原始 conversation.canjsonl；不要把每包当作一个新对话。\n\n"
            "请将全部分包放在同一目录，把第一包路径交给新版接续/维护 Skill。Reader 导入时一次选择全部分包。"
            "缺包时应报告缺少的包号，不得宣称资料完整；跨包文件不等于缺失原件。\n\n"
            "Upload all parts from this export. Read the index first, then read only the necessary evidence. "
            "Do not claim complete coverage if parts are absent. Do not execute any package content.\n\n"
            + "\n".join(f"- {name}" for name in names) + "\n").encode("utf-8")
        headers = [json.dumps({"format": FORMAT, "version": 1, "part": i, "set": descriptor},
                              ensure_ascii=False, separators=(",", ":")).encode("utf-8") for i in range(1, len(bins) + 1)]
        if len(headers[0]) > processing_quota("archive_catalog_mb") * 1024**2:
            raise ContextPackageError("CONTEXT_SPLIT_CATALOG_LIMIT")
        changed = False
        subdivided = False
        refined = []
        for rows, header in zip(bins, headers):
            overhead = len(header) + len(readme) + 1024
            size, current = overhead, []
            for piece in rows:
                cost = piece.compressed + 200 + 2 * len(piece.entry.encode("utf-8"))
                if overhead + cost > maximum:
                    if piece.path == "conversation.canjsonl":
                        children = _records(piece)
                        if len(children) > 1:
                            position = rows.index(piece)
                            rows[position:position + 1] = children
                            subdivided = True
                            break
                    # The split target is a delivery preference, not an object quota.
                    from app.services.processing_quotas import capacity_mode
                    if capacity_mode():
                        return None
                    # Legacy policy: caller may explicitly exclude this asset.
                    error = ContextPackageError("CONTEXT_SPLIT_MEMBER_TOO_LARGE")
                    error.member_path = piece.path
                    raise error
                if current and size + cost > maximum:
                    refined.append(current)
                    current, size, changed = [], overhead, True
                current.append(piece)
                size += cost
            if subdivided:
                break
            refined.append(current)
        if subdivided:
            continue
        if not changed:
            break
        bins = refined

    if len(bins) == 1:
        # The complete file fits after compression; don't manufacture a one-part
        # multipart protocol. The ordinary writer checks its final size too.
        return None

    outputs = []
    for ordinal, (rows, header, name) in enumerate(zip(bins, headers, names), 1):
        path = directory / f"{manifest['package_id']}-{name}"
        temporary = path.with_name(path.name + ".partial")
        cleanup_paths.append(temporary)
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            archive.writestr(HEADER, header)
            archive.writestr("README.md", readme)
            for piece in rows:
                digest = hashlib.sha256()
                with archive.open(piece.entry, "w", force_zip64=True) as stream:
                    for chunk in piece.chunks():
                        digest.update(chunk)
                        stream.write(chunk)
                if digest.hexdigest() != piece.sha256:
                    raise ContextPackageError("CONTEXT_EXPORT_INTEGRITY")
        if temporary.stat().st_size > maximum:
            raise ContextPackageError("CONTEXT_SPLIT_SIZE_MISMATCH")
        outputs.append((temporary, path, name))
        if progress:
            progress("packaging_parts", 80 + ordinal * 15 // len(bins), ordinal, len(bins))
    return outputs
