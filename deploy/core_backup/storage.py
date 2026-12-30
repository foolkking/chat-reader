"""Encrypted immutable blocks. Only an authenticated point makes a backup visible."""
from __future__ import annotations

import hmac
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import zlib

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

BLOCK = 4 * 1024 * 1024
R2_MAX = 10_000_000_000


class BackupError(RuntimeError):
    """Only stable, non-sensitive diagnostic codes may leave the host."""


def require(condition, code):
    if not condition:
        raise BackupError(code)


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode()


def exact_dir(path):
    path = Path(path)
    require(path.is_absolute() and path.is_dir() and path.resolve(strict=True) == path, 'target_unavailable')
    return path


def sync_dir(path):
    if os.name != 'nt':
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def used_bytes(root):
    total = 0
    with os.scandir(root) as entries:
        for entry in entries:
            require(not entry.is_symlink(), 'capacity_unknown')
            if entry.is_dir(follow_symlinks=False):
                total += used_bytes(entry.path)
            else:
                require(entry.is_file(follow_symlinks=False), 'capacity_unknown')
                total += entry.stat(follow_symlinks=False).st_size
    return total


class Store:
    def __init__(self, root, name, key, *, r2=False, capacity=0):
        self.root = exact_dir(root)
        require(re.fullmatch('[a-z][a-z0-9_]{1,38}', name) and len(key) == 32, 'invalid_config')
        require(type(capacity) is int and capacity >= 0 and type(r2) is bool, 'invalid_config')
        self.name = name
        self.prefix = 'crb1-' + name + '-'
        self.r2 = r2
        self.capacity = min(capacity or R2_MAX, R2_MAX) if r2 else capacity
        material = HKDF(algorithm=SHA256(), length=64, salt=None, info=self.prefix.encode()).derive(key)
        self.aead, self.address_key = AESGCM(material[:32]), material[32:]
        self.written = 0
        self.sizes = {}
        self.pending = None
        self.pattern = re.compile(re.escape(self.prefix) + '(block|point-[0-9]{16})-([0-9a-f]{64})')

    @contextmanager
    def writing(self, assets):
        """Do not spend a nearly full remote quota on an incomplete generation."""
        if not self.r2:
            yield
            return
        scratch = Path(tempfile.gettempdir()).resolve()
        require(not scratch.is_relative_to(self.root) and not scratch.is_relative_to(assets), 'invalid_config')
        self.remaining = self.available()
        with tempfile.TemporaryDirectory(dir=scratch, prefix='reader-core-') as directory:
            self.pending = Path(directory)
            try:
                yield
            finally:
                self.pending = None

    def available(self):
        if self.r2:
            require(os.path.ismount(self.root), 'target_unavailable')
        free = self.capacity - used_bytes(self.root) if self.capacity else None
        if not self.r2:
            physical = shutil.disk_usage(self.root).free
            free = physical if free is None else min(free, physical)
        return max(0, free)

    def address(self, data):
        return hmac.digest(self.address_key, data, 'sha256').hex()

    def path(self, name):
        require(self.pattern.fullmatch(name), 'invalid_name')
        path = self.root / name
        require(not path.is_symlink(), 'unsafe_target')
        return path

    def read(self, name):
        path = self.path(name)
        require(path.is_file(), 'missing_block')
        return self._decode(name, path.read_bytes())

    def _decode(self, name, raw):
        try:
            data = zlib.decompress(self.aead.decrypt(raw[:12], raw[12:], name.encode()))
        except Exception as exc:
            raise BackupError('integrity_error') from exc
        require(self.address(data) == name[-64:], 'integrity_error')
        return data

    def put(self, data, kind='block'):
        name = self.prefix + kind + '-' + self.address(data)
        path = self.path(name)
        if not path.exists():
            if self.pending is not None and (self.pending / name).exists():
                return name
            nonce = os.urandom(12)
            raw = nonce + self.aead.encrypt(nonce, zlib.compress(data, 3), name.encode())
            if self.pending is not None:
                require(kind == 'block', 'invalid_name')
                require(self.remaining >= len(raw), 'insufficient_space')
                self.remaining -= len(raw)
                with (self.pending / name).open('xb') as out:
                    out.write(raw)
                self.sizes[name] = len(raw)
                return name
            require(self.available() >= len(raw), 'insufficient_space')
            if self.r2:
                self._upload(name, raw)
            else:
                with tempfile.NamedTemporaryFile(dir=self.root, delete=False) as tmp:
                    try:
                        tmp.write(raw)
                        tmp.flush()
                        os.fsync(tmp.fileno())
                        tmp.close()
                        os.link(tmp.name, path)
                    finally:
                        tmp.close()
                        Path(tmp.name).unlink(missing_ok=True)
                sync_dir(self.root)
            self.written += len(raw)
        require(self.read(name) == data, 'integrity_error')
        self.sizes[name] = path.stat().st_size
        return name

    def _upload(self, name, raw):
        # The helper preserves the basename and serializes quota checks. Never
        # write through the mount, including for a retry after a lost receipt.
        stage = Path('/root') / name
        with stage.open('xb') as stream:
            try:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
                subprocess.run(['r2-upload', str(stage)], check=True, timeout=1800,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            finally:
                stage.unlink(missing_ok=True)
        for _ in range(30):
            path = self.path(name)
            if path.is_file() and path.stat().st_size == len(raw):
                return
            time.sleep(1)
        raise BackupError('target_unavailable')

    def blocks(self, stream):
        result, buf = [], bytearray()
        for part in stream:
            part = memoryview(part)
            while part:
                size = min(BLOCK - len(buf), len(part))
                buf.extend(part[:size])
                part = part[size:]
                if len(buf) == BLOCK:
                    result.append(self.put(bytes(buf)))
                    buf.clear()
        if buf:
            result.append(self.put(bytes(buf)))
        return result

    def latest(self):
        points = sorted(p.name for p in self.root.iterdir() if self.pattern.fullmatch(p.name)
                        and p.name.startswith(self.prefix + 'point-'))
        if not points:
            return None, None
        name = points[-1]
        require(len(points) < 2 or name[:-64] != points[-2][:-64], 'forked_history')
        point = json.loads(self.read(name))
        require(name.startswith(f"{self.prefix}point-{point['generation']:016d}-")
                and point['slot'] == self.name and point['format'] == 1, 'integrity_error')
        return name, point

    @staticmethod
    def dependencies(point):
        refs = {block for group in point['base'].values() for block in group}
        refs.update(b for segment in point['segments'] for b in segment['blocks'])
        refs.update(b for asset in point['assets'].values() for b, _, _ in asset)
        return refs

    def check(self, point, *, deep=False):
        require(set(point['sizes']) == self.dependencies(point), 'integrity_error')
        for name, size in point['sizes'].items():
            path = self.path(name)
            require(path.is_file() and path.stat().st_size == size, 'missing_block')
            if deep:
                self.read(name)

    def prepare(self, point, previous):
        if self.pending is None:
            return
        # Include the encrypted manifest, including its final size index. No
        # upload at all if the complete set cannot fit. Recheck each transfer
        # because unrelated files may have arrived since this calculation.
        sizes = {**(previous or {}).get('sizes', {}), **self.sizes}
        point['sizes'] = {name: sizes[name] for name in self.dependencies(point)}
        manifest_size = 12 + len(zlib.compress(encoded(point), 3)) + 16
        missing = sorted(p.name for p in self.pending.iterdir())
        require(self.latest()[1] == previous, 'forked_history')
        require(self.available() >= manifest_size + sum(point['sizes'][n] for n in missing), 'insufficient_space')
        for name in missing:
            raw = (self.pending / name).read_bytes()
            require(len(raw) == point['sizes'][name], 'integrity_error')
            self._decode(name, raw)
            if not self.path(name).exists():
                require(self.available() >= manifest_size + len(raw), 'insufficient_space')
                self._upload(name, raw)
                self.written += len(raw)
            self.read(name)
            (self.pending / name).unlink()
        self.pending = None

    def publish(self, point, previous):
        sizes = {**(previous or {}).get('sizes', {}), **self.sizes}
        point['sizes'] = {name: sizes[name] for name in self.dependencies(point)}
        self.check(point)
        require(self.latest()[1] == previous, 'forked_history')
        name = self.put(encoded(point), f"point-{point['generation']:016d}")
        require(self.latest() == (name, point), 'target_unavailable')
        return name

    def reclaim(self, verified, *, apply=False):
        # Only an exact restore receipt authorizes local removal. No remote delete API is assumed.
        name, point = self.latest()
        require(point and verified == name and not (self.r2 and apply), 'drill_required')
        self.check(point, deep=True)
        keep = self.dependencies(point) | {name}
        pending = sorted((p.name for p in self.root.iterdir()
                          if self.pattern.fullmatch(p.name) and p.name not in keep),
                         key=lambda entry: (entry.startswith(self.prefix + 'block-'), entry))
        if apply:
            require(self.latest()[0] == name, 'forked_history')
            for entry in pending:
                require(self.path(entry).is_file(), 'unsafe_target')
            # Retire obsolete manifests before any of their unshared blocks.
            # Another run can safely resume after an interrupted unlink.
            for entry in pending:
                self.path(entry).unlink()
            sync_dir(self.root)
        return pending
