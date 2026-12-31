"""Independent, bounded readback of the synthetic browser-generated ZIP64."""
import hashlib
import json
import sys
import zipfile
from pathlib import Path


def verify(path, expected):
    with path.open("rb") as stream:
        assert hashlib.file_digest(stream, "sha256").hexdigest() == expected
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        assert len(names) == len(set(names)) == 15003
        assert archive.getinfo("assets/file-0.bin").file_size == 2**32 + 37
        assert archive.getinfo("assets/file-1.bin").header_offset > 2**32
        manifest = json.loads(archive.read("manifest.json"))
        assert len(manifest["assets"]) == 15000 and not manifest["partial"]
        for i, item in enumerate(manifest["assets"]):
            name = f"assets/file-{i}.bin"
            assert item["path"] == name and item["kind"] == "file"
            root = bytes(32)
            with archive.open(name) as stream:
                if i == 0:
                    zeros = bytes(262144 - 4)
                    for block in range(16384):
                        data = stream.read(262144)
                        assert data == block.to_bytes(4, "little") + zeros
                        root = hashlib.sha256(root + data).digest()
                    last = bytes([91]) * 37
                else:
                    last = f"asset-{i}".encode()
                assert stream.read(262144) == last and stream.read(1) == b""
                assert hashlib.sha256(root + last).hexdigest() == item["root"]
        body = archive.read("conversation.md")
        with archive.open("reader/source.jsonl") as rows:
            for i in range(15000):
                for role in ("user", "assistant"):
                    row = json.loads(next(rows))
                    identity = f"{role}-{i}"
                    assert row["id"] == identity and row["role"] == role
                    assert row["assets"] == ([f"assets/file-{i}.bin"] if role == "user" else [])
                    start = row["offset"]
                    message = body[start:start + row["bytes"]]
                    link = f" [asset](assets/file-{i}.bin)" if role == "user" else ""
                    assert message == f"message-{identity}{link}".encode()
                    assert hashlib.sha256(message).hexdigest() == row["sha256"]
            assert next(rows, None) is None
    return {"turns": 15000, "messages": 30000, "assets": 15000, "members": len(names)}


if __name__ == "__main__":
    print(json.dumps(verify(Path(sys.argv[1]), sys.argv[2])))
