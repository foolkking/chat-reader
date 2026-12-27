"""Bound the dirty cache interval without dropping or truncating asset bytes."""
import hashlib
import io
import os

import pytest

from app.services.assets.asset_store import LocalAssetStore


@pytest.mark.parametrize('bounded', [False, True])
def test_asset_cache_release_interval_and_exact_content(tmp_path, monkeypatch, bounded):
    from app.services.adaptive_import import memory_budget, bounded_io
    monkeypatch.setattr(memory_budget, 'streaming_budget', lambda: bounded)
    released = []
    synced = []
    real_fsync = os.fsync
    def sync(fd):
        synced.append(os.fstat(fd).st_size)
        real_fsync(fd)
    monkeypatch.setattr(os, 'fsync', sync)
    real_release = bounded_io.release_file_cache
    def observe(handle, *, written=False):
        assert written
        released.append(handle.tell())
        real_release(handle, written=written)
    monkeypatch.setattr(bounded_io, 'release_file_cache', observe)
    data = b'1234567890' * 430001
    staged = LocalAssetStore(tmp_path).stage(io.BytesIO(data), max_bytes=len(data))
    assert staged.path.read_bytes() == data
    assert staged.byte_size == len(data)
    assert staged.sha256 == hashlib.sha256(data).hexdigest()
    if bounded:
        assert released[-1] == len(data)
        assert max(b-a for a,b in zip([0]+released, released)) <= 1024**2
    else:
        assert released == []
    assert synced == (released if bounded else [len(data)])

    # Exact boundaries must not be flushed twice. Short reads must never
    # overshoot the 1 MiB window, even when they straddle its end.
    class ShortReads(io.BytesIO):
        def read(self, size=-1):
            return super().read(min(size, 700001))

    for size in (0, 1, 1024**2, 2 * 1024**2, 2 * 1024**2 + 1):
        synced.clear()
        released.clear()
        item = LocalAssetStore(tmp_path).stage(ShortReads(data[:size]), max_bytes=size)
        assert item.path.read_bytes() == data[:size]
        assert item.sha256 == hashlib.sha256(data[:size]).hexdigest()
        expected = [*range(1024**2, size, 1024**2), size] if bounded else [size]
        assert synced == expected
        assert released == (expected if bounded else [])

    store = LocalAssetStore(tmp_path)
    before = set((tmp_path / "quarantine").iterdir())
    def fail_sync(fd):
        raise OSError("failed flush")
    monkeypatch.setattr(os, 'fsync', fail_sync)
    with pytest.raises(OSError, match="failed flush"):
        store.stage(io.BytesIO(b'unpublished'), max_bytes=11)
    assert set((tmp_path / "quarantine").iterdir()) == before
