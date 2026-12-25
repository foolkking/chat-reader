"""Byte-for-byte streaming reproduction of release-d-reader-capacity-v1 (large)."""

import argparse
import bisect
import binascii
import datetime as dt
import hashlib
import json
import platform
import struct
import time
from pathlib import Path

N = 15_000
EACH = 286_332
LENGTH = 4_300_602_183
SHA = "a75d93a7ad235b071db43244b8d3ed658cdc10628d48bae81e206da194504a5c"
LEDGER = "3882d770332191d1082ece6bed39112a51e1378a1a802821a7dc8bacb06eae07"
PREFIX = "7d02f15eba53c1ff5a841544644c7ae397d26298384d32af951581589958f7a3"
FRAMING = "e814e4b7adb58294bef7ffe4c08414483aca515fc75718ef92dbf145d44d636e"
META = "4373fe1afe40913713cd9068bc166b84531d148088ceadddb529412614834b5e"
# DOS times are from the original framing, not the runner clock. The old writer
# used the Windows create_system flag and switched to Zip64 offsets at 2 GiB.
STARTS = [0, 525, 2652, 4771, 6932, 9097, 11267, 13412]
TIMES = [0xB73A, 0xB73B, 0xB73C, 0xB73D, 0xB740, 0xB741, 0xB742, 0xB743]


def require(ok, label):
    if not ok:
        raise ValueError(label)


def asset_name(i):
    return f"assets/attachment-{i:05d}.bin"


def members():
    md = "".join(
        f"## User\nSynthetic prompt {i}.\n\n[Attachment {i}]({asset_name(i)})\n\n"
        f"## Assistant\nSynthetic response {i}.\n\n"
        for i in range(N)
    ).encode()
    require(len(md) == 1796670, "markdown length")
    yield "conversation.md", md, 0, 33
    del md
    manifest = (
        '{"version":"1","messages":['
        + ",".join('{"id":"synthetic-message-%05d"}' % i for i in range(2 * N))
        + '],"assets":['
        + ",".join('{"path":"%s","kind":"file"}' % asset_name(i) for i in range(N))
        + "]}"
    ).encode()
    require(len(manifest) == 1785039, "manifest length")
    yield "manifest.json", manifest, TIMES[0], 0x5D98
    del manifest
    for i in range(N):
        payload = hashlib.shake_256(f"20260814:attachment-metadata:{i}".encode()).digest(EACH)
        yield asset_name(i), payload, TIMES[bisect.bisect_right(STARTS, i) - 1], 0x5D98


def replay(receipt, hashes):
    require(not hashes and not receipt, "fresh replay required")
    offset = 0
    directory = bytearray()
    digest = hashlib.sha256()
    ledger = hashlib.sha256()
    head = bytearray()
    framed = hashlib.sha256()
    frame = bytearray()
    for idx, (name, body, dos_time, date) in enumerate(members()):
        path = name.encode("ascii")
        crc = binascii.crc32(body)
        n = len(body)
        local = (
            struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0, 0, dos_time, date, crc, n, n, len(path), 0) + path
        )
        extra = struct.pack("<HHQ", 1, 8, offset) if offset > 0x7FFFFFFF else b""
        v = 45 if extra else 20
        directory.extend(
            struct.pack(
                "<IHHHHHHIIIHHHHHII",
                0x02014B50,
                v,
                v,
                0,
                0,
                dos_time,
                date,
                crc,
                n,
                n,
                len(path),
                len(extra),
                0,
                0,
                0,
                0o600 << 16,
                0xFFFFFFFF if extra else offset,
            )
        )
        directory.extend(path + extra)
        frame.extend(local)
        if idx < 2:
            frame.extend(body)
        else:
            framed.update(struct.pack("<I", len(frame)))
            framed.update(frame)
            frame.clear()
            h = hashlib.sha256(body).hexdigest()
            hashes.append(h)
            ledger.update(f"{idx - 2}\t{name}\t{n}\t{h}\n".encode())
        for chunk in (local, body):
            if len(head) < 65536:
                head.extend(chunk[: 65536 - len(head)])
            digest.update(chunk)
            offset += len(chunk)
            yield chunk
    count, size = N + 2, len(directory)
    directory.extend(struct.pack("<IQHHIIQQQQ", 0x06064B50, 44, 45, 45, 0, 0, count, count, size, offset))
    directory.extend(struct.pack("<IIQI", 0x07064B50, 0, offset + size, 1))
    directory.extend(struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, count, count, size, 0xFFFFFFFF, 0))
    framed.update(directory)
    digest.update(directory)
    offset += len(directory)
    require(len(hashes) == len(set(hashes)) == N, "asset cardinality")
    require(ledger.hexdigest() == LEDGER, "ordered asset ledger")
    require(hashlib.sha256(head).hexdigest() == PREFIX, "head64k")
    require(framed.hexdigest() == FRAMING, "historical framing digest: " + framed.hexdigest())
    require(offset == LENGTH and digest.hexdigest() == SHA, "ZIP64 digest: " + digest.hexdigest())
    yield bytes(directory)
    receipt.update(
        sha256=digest.hexdigest(),
        zip_bytes=offset,
        asset_ledger=ledger.hexdigest(),
        turns=N,
        messages=N * 2,
        unique_assets=len(set(hashes)),
        asset_bytes_each=EACH,
        asset_payload_bytes=N * EACH,
        framing_sha256=framed.hexdigest(),
        first_64k_sha256=PREFIX,
    )


def verify(historical_meta=None):
    start = time.monotonic()
    receipt, hashes = {}, []
    n = sum(map(len, replay(receipt, hashes)))
    require(n == LENGTH, "truncated generator")
    if historical_meta:
        raw = Path(historical_meta).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == META, "old metadata digest")
        ref = json.loads(raw)
        require(
            ref["attachment_hashes"] == hashes
            and ref["sha256"] == SHA
            and ref["turn_count"] == N
            and ref["message_count"] == 2 * N
            and ref["source_bytes"] == n,
            "metadata mismatch",
        )
        receipt.update(historical_metadata_sha256=META, ordered_hashes_matched=N)
    receipt.update(
        elapsed_s=round(time.monotonic() - start, 4),
        python=platform.python_version(),
        finished=dt.datetime.now().astimezone().isoformat(),
        result="verified",
        zip_written=False,
    )
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--historical-meta")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = verify(args.historical_meta)
    if args.output:
        with args.output.open("x", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
    print(json.dumps(report))
