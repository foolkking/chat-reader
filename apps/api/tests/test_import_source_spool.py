"""Real multipart boundaries, anonymous source publication and the copy fallback."""
import asyncio
import errno
import hashlib
import os
from types import SimpleNamespace
import uuid

import pytest
from starlette.datastructures import Headers

from app.services.fixed_append_upload import AppendMultipartParser, upload_form
from app.services.storage import local_storage as storage


def parse_source(root, content):
    async def chunks():
        yield b'--part\r\nContent-Disposition: form-data; name="files"; filename="input.zip"\r\n\r\n'
        yield content[:17]
        for offset in range(17, len(content), 65536):
            yield content[offset:offset + 65536]
        yield b"\r\n--part--\r\n"

    parser = AppendMultipartParser(
        Headers({"Content-Type": "multipart/form-data; boundary=part"}), chunks(), source_dir=root.resolve())
    parser.spool_max_size = 32
    form = asyncio.run(parser.parse())
    handle = form["files"].file
    assert parser.finished and parser._files_to_close_on_error == [handle]
    assert isinstance(handle, storage.ImportSpool)
    return handle


@pytest.mark.parametrize("fallback", [False, True])
def test_large_multipart_uses_one_owned_source_when_supported(tmp_path, monkeypatch, fallback):
    monkeypatch.setattr(storage, "get_settings", lambda: SimpleNamespace(import_storage_dir=tmp_path))
    if fallback:
        def unsupported(self):
            raise OSError(errno.EOPNOTSUPP, "No anonymous files on this volume")
        monkeypatch.setattr(storage.ImportSpool, "_open_anonymous", unsupported)
    raw = bytes(range(256)) * 16400 + b"last"
    handle = parse_source(tmp_path, raw)
    identity = uuid.uuid4()
    folder = tmp_path / str(identity)
    folder.mkdir()
    existing = folder / "input.zip"
    existing.write_bytes(b"previous source")
    try:
        assert handle.tell() == 0
        inode = os.fstat(handle.fileno())
        assert inode.st_size == len(raw)
        stored, checksum = storage.save_import_file_stream(identity, "input.zip", handle,
                                                           max_bytes=len(raw), check_disk=True)
        path = folder / stored.safe_filename
        assert existing.read_bytes() == b"previous source" and path.name == "input_1.zip"
        assert stored.byte_size == len(raw) and checksum == hashlib.sha256(raw).hexdigest()
        assert path.read_bytes() == raw
        if fallback or not hasattr(os, "O_TMPFILE"):
            assert not os.path.samestat(inode, path.stat())
        elif handle._linkable:
            # A volume that accepted O_TMPFILE must actually publish the
            # original inode here. A silent second copy fails this check.
            assert handle._sealed
            assert os.path.samestat(inode, path.stat())
        else:
            assert not os.path.samestat(inode, path.stat())
        if handle._sealed:
            assert os.path.samestat(inode, path.stat())
            with pytest.raises(ValueError, match="already been published"):
                handle.write(b"changed")
            assert path.read_bytes() == raw
    finally:
        handle.close()
    assert set(folder.iterdir()) == {existing, path}


def test_large_append_records_staging_and_publication_bytes(tmp_path, monkeypatch, request):
    """Exercise real multipart rollover without constructing the source in RAM."""
    monkeypatch.setattr(storage, "get_settings", lambda: SimpleNamespace(import_storage_dir=tmp_path))
    expected = hashlib.sha256()
    block = bytes(range(256)) * 4096
    size = 256 * len(block) + 4

    async def chunks():
        yield b'--part\r\nContent-Disposition: form-data; name="files"; filename="large.zip"\r\n\r\n'
        for _ in range(256):
            expected.update(block)
            yield block
        expected.update(b"tail")
        yield b"tail\r\n--part--\r\n"

    parser = AppendMultipartParser(
        Headers({"Content-Type": "multipart/form-data; boundary=part"}), chunks(), source_dir=tmp_path.resolve())
    form = asyncio.run(parser.parse())
    handle = form["files"].file
    identity = uuid.uuid4()
    try:
        assert parser.finished and isinstance(handle, storage.ImportSpool)
        source = os.fstat(handle.fileno())
        assert source.st_size == size
        stored, digest = storage.save_import_file_stream(
            identity, "large.zip", handle, max_bytes=size, check_disk=True,
        )
        path = tmp_path / str(identity) / stored.safe_filename
        published = path.stat()
        assert stored.byte_size == published.st_size == size
        assert digest == expected.hexdigest()
        with path.open("rb") as saved:
            assert hashlib.file_digest(saved, "sha256").hexdigest() == digest
        same = os.path.samestat(source, published)
        assert same == handle._sealed
        if handle._linkable:
            assert same
        request.node.user_properties.extend([
            ("append_staged_bytes", source.st_size),
            ("append_second_file_bytes", 0 if same else published.st_size),
            ("append_same_inode", same),
        ])
    finally:
        handle.close()
    assert list(path.parent.iterdir()) == [path]
    path.unlink()


def test_interrupted_and_over_limit_sources_have_no_published_bytes(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "get_settings", lambda: SimpleNamespace(import_storage_dir=tmp_path))
    data = b"synthetic data" * 6000
    handle = parse_source(tmp_path, data)
    handle.close()
    assert not list(tmp_path.iterdir())
    handle = parse_source(tmp_path, data)
    try:
        with pytest.raises(ValueError, match="configured per-file limit"):
            storage.save_import_file_stream(uuid.uuid4(), "input.zip", handle, max_bytes=len(data) - 1)
    finally:
        handle.close()
    assert not [p for p in tmp_path.rglob("*") if p.is_file()]


@pytest.mark.parametrize("failure", [errno.EXDEV, errno.EPERM, errno.EEXIST, errno.ENOSPC])
def test_publish_failure_rewinds_only_for_supported_copy_fallback(tmp_path, monkeypatch, failure):
    from app.services.uploads import UploadLimitError

    monkeypatch.setattr(storage, "get_settings", lambda: SimpleNamespace(import_storage_dir=tmp_path))
    raw = b"synthetic multipart payload" * 5800
    handle = parse_source(tmp_path, raw)
    identity = uuid.uuid4()
    destination = tmp_path / str(identity) / "input.zip"
    attempts = []

    def denied(fd, path):
        assert fd == handle.fileno() and path == destination
        attempts.append(path)
        if failure == errno.EEXIST:
            path.write_bytes(b"concurrent upload")
        raise OSError(failure, "Synthetic link failure")

    # Emulate just the unlinked descriptor on systems without O_TMPFILE.
    # The copy, seek, admission, error handling and cleanup operate on real files.
    if not handle._linkable:
        handle._linkable = True
        handle._digest = hashlib.sha256(raw)
        monkeypatch.setattr(storage, "os", SimpleNamespace(
            fstat=lambda fd: SimpleNamespace(st_nlink=0, st_size=os.fstat(fd).st_size),
            SEEK_END=os.SEEK_END, fsync=os.fsync, replace=os.replace))
    monkeypatch.setattr(handle, "_link_source", denied)
    handle.seek(31)
    try:
        def save():
            return storage.save_import_file_stream(identity, "input.zip", handle,
                                                   max_bytes=len(raw), check_disk=True)

        if failure == errno.EEXIST:
            with pytest.raises(FileExistsError):
                save()
            assert destination.read_bytes() == b"concurrent upload"
        elif failure == errno.ENOSPC:
            with pytest.raises(UploadLimitError) as exc:
                save()
            assert exc.value.status_code == 507 and not destination.exists()
        else:
            stored, checksum = save()
            assert stored.byte_size == len(raw) and checksum == hashlib.sha256(raw).hexdigest()
            assert destination.read_bytes() == raw
            assert not os.path.samestat(os.fstat(handle.fileno()), destination.stat())
        assert attempts == [destination] and not handle._sealed
    finally:
        handle.close()
    assert not list(tmp_path.rglob("*.part"))


def test_disconnect_closes_the_owned_multipart_source(tmp_path, monkeypatch):
    from app.core import config
    from starlette.requests import ClientDisconnect

    monkeypatch.setattr(config, "get_settings", lambda: SimpleNamespace(import_storage_dir=tmp_path))
    handles = []
    original = AppendMultipartParser.on_part_data

    def observe(parser, *args):
        original(parser, *args)
        handles.append(parser._current_part.file.file)

    monkeypatch.setattr(AppendMultipartParser, "on_part_data", observe)
    monkeypatch.setattr(AppendMultipartParser, "spool_max_size", 32)

    async def stream():
        yield b'--part\r\nContent-Disposition: form-data; name="files"; filename="input.zip"\r\n\r\n'
        yield b"data" * 4096
        raise ClientDisconnect()

    async def upload():
        request = SimpleNamespace(headers=Headers({"Content-Type": "multipart/form-data; boundary=part"}),
                                  stream=stream)
        async with upload_form(request, 1):
            pytest.fail("A partial source reached the consumer.")

    with pytest.raises(ClientDisconnect):
        asyncio.run(upload())
    assert handles and all(handle.closed for handle in handles)
    assert not list(tmp_path.iterdir())
