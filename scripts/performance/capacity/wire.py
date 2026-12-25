"""Bounded streaming primitives. Input bytes must be raw transfer payload, never auto-decoded."""

import codecs
import json
import re
import zlib
from hashlib import sha256
from truth import check, Reject, strict_dict, bad_constant, fields

CHUNK = 65536


def blocks(f):
    while True:
        b = f.read(CHUNK)
        if b == b"":
            return
        check(isinstance(b, bytes), "read.binary")
        yield b


class Count:
    def __init__(self):
        self.h = sha256()
        self.head = sha256()
        self.n = 0
        self.eof = False

    def wrap(self, it):
        for b in it:
            check(isinstance(b, bytes), "wire.binary")
            if not b:
                continue
            if self.n < 65536:
                self.head.update(b[: 65536 - self.n])
            self.n += len(b)
            self.h.update(b)
            yield b
        self.eof = True

    def finish(self, expected=None, kind="wire", i=None):
        check(self.eof, kind + ".eof", i)
        result = dict(sha256=self.h.hexdigest(), byte_size=self.n)
        if expected is not None:
            fields(result, expected, kind, i)
        return result


def consume(it):
    for _ in it:
        pass


def measure(it, expected=None, kind="wire", i=None):
    c = Count()
    consume(c.wrap(it))
    return c.finish(expected, kind, i)


def gzip_data(it):
    z = zlib.decompressobj(31)
    try:
        for b in it:
            while b:
                check(not z.eof, "gzip.trailing")
                data = z.decompress(b, CHUNK)
                b = z.unconsumed_tail
                check(not z.unused_data, "gzip.trailing")
                if data:
                    yield data
        check(z.eof, "gzip.truncated")
    except zlib.error:
        raise Reject("gzip.integrity") from None


def lines(it):
    pending = bytearray()
    for b in it:
        at = 0
        while (stop := b.find(b"\n", at)) >= 0:
            pending.extend(b[at:stop])
            yield bytes(pending)
            pending.clear()
            at = stop + 1
        pending.extend(b[at:])
    check(not pending, "text.missing_final_lf")


class StreamJSON:
    """Stream selected arrays or maps. Unselected scalar records use strict stdlib JSON.
    Only one fixed-fixture row plus a chunk is retained per array. Duplicate keys fail.
    """

    def __init__(self, it):
        self.src = iter(it)
        self.d = codecs.getincrementaldecoder("utf-8")("strict")
        self.buf = ""
        self.pos = 0
        self.eof = False
        self.decoder = json.JSONDecoder(object_pairs_hook=strict_dict, parse_constant=bad_constant)

    def fill(self):
        if self.eof:
            return False
        b = next(self.src, None)
        self.eof = b is None
        self.buf = self.buf[self.pos :] + self.d.decode(b or b"", final=self.eof)
        self.pos = 0
        return True

    def peek(self):
        while True:
            self.pos = re.compile(r"[ \n\t\r]*").match(self.buf, self.pos).end()
            if self.pos < len(self.buf):
                return self.buf[self.pos]
            if not self.fill():
                return ""

    def expect(self, c):
        check(self.peek() == c, "json.syntax")
        self.pos += 1

    def atom(self):
        check(self.peek(), "json.truncated")
        while True:
            try:
                value, end = self.decoder.raw_decode(self.buf, self.pos)
            except json.JSONDecodeError:
                check(self.fill(), "json.invalid")
                continue
            if not self.eof and (
                end == len(self.buf) or (type(value) in (int, float) and self.buf[end] in "eE.")
            ):
                self.fill()
                continue
            self.pos = end
            return value

    def array(self, fn, handlers=None):
        self.expect("[")
        n = 0
        if self.peek() != "]":
            while True:
                item = self.obj(handlers) if handlers is not None else self.atom()
                fn(item, n)
                n += 1
                if self.peek() == "]":
                    break
                self.expect(",")
        self.expect("]")
        return n

    def obj(self, handlers=None):
        self.expect("{")
        result = {}
        if self.peek() != "}":
            while True:
                k = self.atom()
                check(isinstance(k, str) and k not in result, "json.duplicate_key")
                self.expect(":")
                result[k] = handlers[k](self) if handlers and k in handlers else self.atom()
                if self.peek() == "}":
                    break
                self.expect(",")
        self.expect("}")
        return result

    def read(self, handlers=None):
        value = self.obj(handlers)
        check(not self.peek(), "json.trailing")
        return value
