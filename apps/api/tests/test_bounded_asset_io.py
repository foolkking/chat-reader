"""Bound the dirty cache interval without dropping or truncating asset bytes."""
import hashlib
import io

import pytest

from app.services.assets.asset_store import LocalAssetStore


@pytest.mark.parametrize('bounded', [False, True])
def test_asset_cache_release_interval_and_exact_content(tmp_path, monkeypatch, bounded):
    from app.services.adaptive_import import memory_budget, bounded_io
    monkeypatch.setattr(memory_budget, 'streaming_budget', lambda: bounded)
    released = []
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
