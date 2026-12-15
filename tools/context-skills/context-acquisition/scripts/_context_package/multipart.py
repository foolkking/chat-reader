"""Independent ZIP parts, exposed as one read-only logical Context archive.

No extraction, executable members, path guessing, or binary split ZIP volumes.
The same module is shipped with the two Context reading Skills.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import unicodedata
import zipfile
import zlib
from contextlib import ExitStack
from pathlib import Path, PurePosixPath

from .safety import load_protocol_json, is_safe_member_name

FORMAT = "chat-reader-context-part"
HEADER = "context-part.json"


class PartsError(ValueError):
    pass


def require(condition, message="Context 分包校验失败；未恢复任何内容。"):
    if not condition:
        raise PartsError(message)


def read_header(archive, maximum=8 * 1024**2):
    if HEADER not in archive.namelist():
        return None
    info = archive.getinfo(HEADER)
    require(0 < info.file_size <= maximum, "Context 分包目录超过可用额度。")
    with archive.open(info) as stream:
        raw = stream.read(info.file_size + 1)
    require(len(raw) == info.file_size)
    header = load_protocol_json(raw.decode("utf-8"))
    require(isinstance(header, dict) and header.get("format") == FORMAT and header.get("version") == 1)
    require(type(header.get("part")) is int and isinstance(header.get("set"), dict))
    return header


class _Pieces(io.RawIOBase):
    def __init__(self, sources):
        self.sources = iter(sources)
        self.stream = None
        self.expected = None
        self.digest = None
        self.count = 0
        self.archive_file = None

    def readable(self):
        return True

    def readinto(self, target):
        while True:
            if self.stream is None:
                try:
                    archive, self.expected = next(self.sources)
                except StopIteration:
                    return 0
                self.stream = archive.open(self.expected["entry"])
                self.archive_file = archive.fp
                self.digest, self.count = hashlib.sha256(), 0
            chunk = self.stream.read(len(target))
            if chunk:
                self.digest.update(chunk)
                self.count += len(chunk)
                if self.count % (4 * 1024**2) < len(chunk):
                    self._release_cache()
                require(self.count <= self.expected["size"])
                target[:len(chunk)] = chunk
                return len(chunk)
            self.stream.close()
            self._release_cache()
            self.stream = None
            require(self.count == self.expected["size"] and self.digest.hexdigest() == self.expected["sha256"],
                    "Context 分包内容与校验清单不一致。")

    def close(self):
        if self.stream is not None:
            self.stream.close()
        self._release_cache()
        super().close()

    def _release_cache(self):
        if self.archive_file is not None and hasattr(os, "posix_fadvise"):
            try:
                os.posix_fadvise(self.archive_file.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
            except (OSError, ValueError, AttributeError):
                pass  # advisory only, never disables memory admission


class PartsArchive:
    """ZipFile-compatible logical view. All parts are required before use.

    API callers supply owned upload paths and policy bounds. Desktop Skills use
    safe sibling filenames declared in the first part (never scan directories).
    """
    def __init__(self, paths, *, catalog_bytes=8 * 1024**2, entries=100000,
                 expanded_bytes=2 * 1024**3, member_bytes=512 * 1024**2, ratio=200,
                 checkpoint=lambda: None):
        self.resources = ExitStack()
        self.checkpoint = checkpoint
        try:
            require(0 < len(paths) <= entries, "Context 分包数量超过配置额度。")
            opened, ordinals, shared, physical_entries = [], [], None, 0
            for path in paths:
                checkpoint()
                archive = self.resources.enter_context(zipfile.ZipFile(path))
                physical_entries += len(archive.infolist())
                require(physical_entries <= entries, "Context 整组文件数量超过配置额度。")
                header = read_header(archive, catalog_bytes)
                require(header is not None)
                if shared is None:
                    shared = header["set"]
                require(header["set"] == shared, "混入了不同次导出的 Context 分包。")
                ordinals.append(header["part"])
                opened.append(archive)
            require(bool(opened), "请选择同一次导出的全部 Context 分包。")
            self.descriptor = shared
            names, pieces, package = shared.get("parts"), shared.get("pieces"), shared.get("package")
            require(isinstance(names, list) and 1 < len(names) <= entries)
            require(all(isinstance(n, str) and PurePosixPath(n).name == n and is_safe_member_name(n) for n in names))
            require(len(set(n.casefold() for n in names)) == len(names))
            require(len(opened) == len(names), f"Context 分包不完整：需要 {len(names)} 包，收到 {len(opened)} 包。")
            require(sorted(ordinals) == list(range(1, len(names) + 1)), "Context 分包重复或缺失。")
            require(isinstance(package, dict) and package.get("format") == "chat-reader-context-package")
            require(shared.get("package_id") == package.get("package_id"))
            require(isinstance(pieces, list) and len(pieces) <= entries)
            by_part = dict(zip(ordinals, opened))
            expected = {i: {HEADER, "README.md"} for i in by_part}
            self.logical = {}
            total = 0
            for piece in pieces:
                require(isinstance(piece, dict))
                path, entry, ordinal = piece.get("path"), piece.get("entry"), piece.get("part")
                require(isinstance(path, str) and is_safe_member_name(path) and path != "manifest.json")
                require(isinstance(entry, str) and is_safe_member_name(entry) and entry not in {HEADER, "README.md"})
                require(type(ordinal) is int and ordinal in by_part and entry not in expected[ordinal])
                require(type(piece.get("size")) is int and 0 <= piece["size"] <= member_bytes)
                require(type(piece.get("offset")) is int and piece["offset"] >= 0)
                require(isinstance(piece.get("sha256"), str) and len(piece["sha256"]) == 64)
                expected[ordinal].add(entry)
                self.logical.setdefault(path, []).append((by_part[ordinal], piece))
                total += piece["size"]
                require(total <= expanded_bytes, "Context 整组解压大小超过配置额度。")
            require(set(self.logical) == set(package.get("files", {})))
            self.infos = []
            canonical_paths = set()
            for path, chunks in self.logical.items():
                canonical = unicodedata.normalize("NFC", path).casefold()
                require(canonical not in canonical_paths)
                canonical_paths.add(canonical)
                offset, compressed = 0, 0
                for archive, piece in chunks:
                    require(piece["offset"] == offset, "Context 正文片段有缺口或重叠。")
                    info = archive.getinfo(piece["entry"])
                    require(info.file_size == piece["size"])
                    offset += piece["size"]
                    compressed += info.compress_size
                require(offset == package["files"][path]["byte_size"] and offset <= member_bytes)
                info = zipfile.ZipInfo(path)
                info.file_size, info.compress_size = offset, compressed
                self.infos.append(info)
            for ordinal, archive in by_part.items():
                infos = archive.infolist()
                require(len(infos) == len(expected[ordinal]) and {i.filename for i in infos} == expected[ordinal])
                for info in infos:
                    require(not info.flag_bits & 1 and stat.S_IFMT(info.external_attr >> 16) in {0, stat.S_IFREG})
                    require(info.file_size <= member_bytes)
                    require(not info.file_size or info.file_size / max(1, info.compress_size) <= ratio)
            self.manifest = json.dumps(package, ensure_ascii=False).encode("utf-8")
            require(len(self.manifest) <= catalog_bytes)
            info = zipfile.ZipInfo("manifest.json")
            info.file_size = info.compress_size = len(self.manifest)
            info.CRC = zlib.crc32(self.manifest)
            self.infos.insert(0, info)
            # Verify every logical member before exposing even the first message.
            for path, expected_file in package["files"].items():
                digest, crc = hashlib.sha256(), 0
                with self.open(path) as stream:
                    while chunk := stream.read(64 * 1024):
                        checkpoint()
                        digest.update(chunk)
                        crc = zlib.crc32(chunk, crc)
                require(digest.hexdigest() == expected_file["sha256"])
                self.getinfo(path).CRC = crc
        except BaseException:
            self.close()
            raise

    def namelist(self):
        return [i.filename for i in self.infos]

    def infolist(self):
        return self.infos

    def getinfo(self, name):
        return next((i for i in self.infos if i.filename == name), None) or self._missing(name)

    def _missing(self, name):
        raise KeyError(name)

    def open(self, name, mode="r"):
        require(mode == "r")
        name = name.filename if isinstance(name, zipfile.ZipInfo) else name
        if name == "manifest.json":
            return io.BytesIO(self.manifest)
        return io.BufferedReader(_Pieces(self.logical[name]), buffer_size=64 * 1024)

    def read(self, name):
        with self.open(name) as stream:
            return stream.read()

    def close(self):
        self.resources.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def sibling_paths(first, header):
    root = Path(first).resolve().parent
    names = header["set"].get("parts", [])
    require(isinstance(names, list) and names)
    result = []
    for name in names:
        require(isinstance(name, str) and PurePosixPath(name).name == name and is_safe_member_name(name))
        path = root / name
        require(path.is_file() and not path.is_symlink() and path.resolve().parent == root,
                f"缺少 Context 分包：{name}。请把同一次导出的所有分包放在同一目录。")
        result.append(path)
    return result
