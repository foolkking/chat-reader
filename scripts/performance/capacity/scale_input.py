"""Additional streaming ZIP64 inputs. Only used by the isolated capacity experiment."""
import hashlib
import zipfile
from collections import deque

PROFILES = {'count': (22_500, 190_888), 'file': (12, 512 << 20), 'combined': (22_500, 381_776)}


def asset_name(index):
    return f'assets/attachment-{index:05d}.bin'


class Pipe:
    def __init__(self):
        self.q = deque()

    def write(self, chunk):
        if chunk:
            self.q.append(bytes(chunk))
        return len(chunk)

    def flush(self):
        pass

    def drain(self):
        while self.q:
            yield self.q.popleft()


def info(name):
    entry = zipfile.ZipInfo(name, date_time=(2026, 12, 29, 0, 0, 0))
    entry.create_system = 3
    entry.external_attr = 0o600 << 16
    return entry


def archive(n, each, hashes):
    pipe = Pipe()
    with zipfile.ZipFile(pipe, 'w', compression=zipfile.ZIP_STORED, allowZip64=True) as z:
        z.writestr(info('conversation.md'), ''.join(
            f'## User\nSynthetic prompt {i}.\n\n[Attachment {i}]({asset_name(i)})\n\n'
            f'## Assistant\nSynthetic response {i}.\n\n' for i in range(n)).encode())
        yield from pipe.drain()
        z.writestr(info('manifest.json'), ('{"version":"1","messages":['
            + ','.join('{"id":"synthetic-message-%05d"}' % i for i in range(2 * n))
            + '],"assets":[' + ','.join('{"path":"%s","kind":"file"}' % asset_name(i) for i in range(n)) + ']}').encode())
        yield from pipe.drain()
        for i in range(n):
            h = hashlib.sha256()
            with z.open(info(asset_name(i)), 'w') as stream:
                for offset in range(0, each, 1 << 20):
                    length = min(each - offset, 1 << 20)
                    block = hashlib.shake_256(f'20261229:scale:{i}:{offset}'.encode()).digest(length)
                    stream.write(block)
                    h.update(block)
                    yield from pipe.drain()
            hashes.append(h.hexdigest())
            yield from pipe.drain()
    yield from pipe.drain()


def stream(name, receipt, hashes):
    assert not receipt and not hashes
    n, each = PROFILES[name]
    total = 0
    digest = hashlib.sha256()
    for part in archive(n, each, hashes):
        digest.update(part)
        total += len(part)
        yield part
    assert len(hashes) == len(set(hashes)) == n
    ledger = hashlib.sha256()
    for i, sha in enumerate(hashes):
        ledger.update(f'{i}\t{asset_name(i)}\t{each}\t{sha}\n'.encode('ascii'))
    receipt.update(sha256=digest.hexdigest(), zip_bytes=total, asset_ledger=ledger.hexdigest(),
                   turns=n, messages=n * 2, unique_assets=n, asset_bytes_each=each, asset_payload_bytes=each * n)

EXPECTED = {
    "count": {
        "sha256": "79283fc9164c57b04bd0c607707041dfdc4f9d47cf57fa5a70492eeae8f2d8da",
        "zip_bytes": 4303789931,
        "asset_ledger": "5c86d0405563b5ac92bc3145afad34dc6ce84161e9185a75428ac314d6069a5e",
        "turns": 22500,
        "messages": 45000,
        "unique_assets": 22500,
        "asset_bytes_each": 190888,
        "asset_payload_bytes": 4294980000
    },
    "file": {
        "sha256": "b58f15a6f16ed384a0c75ca0f27dd8dd140eb3b201554981f47e619f7463de32",
        "zip_bytes": 6442455923,
        "asset_ledger": "fcbeae3070432f199ad7ff3c9d8a890d0ccc50802801c0ebbad78f4bcd225030",
        "turns": 12,
        "messages": 24,
        "unique_assets": 12,
        "asset_bytes_each": 536870912,
        "asset_payload_bytes": 6442450944
    },
    "combined": {
        "sha256": "fe44dab9d93c2e764e27833654511cbf420c964c0033681e0bc91bdb2e5bddec",
        "zip_bytes": 8598837227,
        "asset_ledger": "65bc485020f40244b948d39171b9505e00b6e3cc302932a7a6c2f22482e66f2c",
        "turns": 22500,
        "messages": 45000,
        "unique_assets": 22500,
        "asset_bytes_each": 381776,
        "asset_payload_bytes": 8589960000
    }
}

def source(profile):
    pinned = EXPECTED[profile]
    n, each = PROFILES[profile]

    def replay(receipt, hashes):
        yield from stream(profile, receipt, hashes)
        if receipt != pinned:
            raise RuntimeError('Supplemental ZIP64 receipt mismatch')

    return n, each, pinned['zip_bytes'], pinned['sha256'], replay
