"""Strict decoder for PostgreSQL's pgoutput protocol version 1.

This module deliberately does not apply decoded changes.  A backup consumer
must validate table policy, transaction boundaries, schema identity, and
durable checkpoint ordering before it can advance a logical replication slot.
Unknown messages and incomplete transactions fail closed.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
import struct
from typing import Iterable, Iterator, TypeAlias


class LogicalReplicationError(ValueError):
    """The byte stream is truncated, malformed, or uses an unsupported message."""


@dataclass(frozen=True)
class Column:
    name: str
    type_oid: int
    type_modifier: int
    is_key: bool


@dataclass(frozen=True)
class Relation:
    relation_id: int
    namespace: str
    name: str
    replica_identity: str
    columns: tuple[Column, ...]


@dataclass(frozen=True)
class Begin:
    final_lsn: int
    commit_time: int
    xid: int


@dataclass(frozen=True)
class Commit:
    flags: int
    commit_lsn: int
    end_lsn: int
    commit_time: int


@dataclass(frozen=True)
class TupleField:
    kind: str
    value: memoryview | None


@dataclass(frozen=True)
class TupleData:
    fields: tuple[TupleField, ...]


@dataclass(frozen=True)
class Insert:
    relation_id: int
    new: TupleData


@dataclass(frozen=True)
class Update:
    relation_id: int
    old_kind: str | None
    old: TupleData | None
    new: TupleData


@dataclass(frozen=True)
class Delete:
    relation_id: int
    old_kind: str
    old: TupleData


@dataclass(frozen=True)
class Truncate:
    relation_ids: tuple[int, ...]
    options: int


@dataclass(frozen=True)
class Origin:
    lsn: int
    name: str


@dataclass(frozen=True)
class Type:
    type_id: int
    namespace: str
    name: str


@dataclass(frozen=True)
class LogicalMessage:
    transactional: bool
    lsn: int
    prefix: str
    content: memoryview


ProtocolMessage: TypeAlias = (
    Begin | Commit | Relation | Insert | Update | Delete | Truncate | Origin | Type | LogicalMessage
)


@dataclass(frozen=True)
class Transaction:
    begin: Begin
    messages: tuple[ProtocolMessage, ...]
    relations: tuple[Relation, ...]
    commit: Commit


class _Reader:
    def __init__(self, payload: bytes | bytearray | memoryview):
        self.payload = memoryview(payload)
        self.offset = 0

    def _take(self, size: int) -> memoryview:
        if size < 0 or self.offset + size > len(self.payload):
            raise LogicalReplicationError("truncated pgoutput message")
        start = self.offset
        self.offset += size
        return self.payload[start : self.offset]

    def u8(self) -> int:
        return self._take(1)[0]

    def u16(self) -> int:
        return struct.unpack("!H", self._take(2))[0]

    def u32(self) -> int:
        return struct.unpack("!I", self._take(4))[0]

    def i32(self) -> int:
        return struct.unpack("!i", self._take(4))[0]

    def u64(self) -> int:
        return struct.unpack("!Q", self._take(8))[0]

    def i64(self) -> int:
        return struct.unpack("!q", self._take(8))[0]

    def cstring(self) -> str:
        end = self.payload[self.offset :].tobytes().find(b"\0")
        if end < 0:
            raise LogicalReplicationError("unterminated pgoutput string")
        raw = self._take(end)
        self._take(1)
        try:
            return raw.tobytes().decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise LogicalReplicationError("invalid UTF-8 in pgoutput string") from exc

    def tuple_data(self) -> TupleData:
        count = self.u16()
        fields: list[TupleField] = []
        for _ in range(count):
            kind = chr(self.u8())
            if kind == "n":
                fields.append(TupleField(kind="null", value=None))
            elif kind == "u":
                fields.append(TupleField(kind="unchanged", value=None))
            elif kind in {"t", "b"}:
                size = self.i32()
                if size < 0:
                    raise LogicalReplicationError("negative pgoutput tuple field length")
                fields.append(TupleField(kind="text" if kind == "t" else "binary", value=self._take(size)))
            else:
                raise LogicalReplicationError("unknown pgoutput tuple field encoding")
        return TupleData(tuple(fields))

    def finish(self) -> None:
        if self.offset != len(self.payload):
            raise LogicalReplicationError("trailing bytes in pgoutput message")


def parse_message(payload: bytes | bytearray | memoryview) -> ProtocolMessage:
    """Parse exactly one pgoutput protocol-v1 message."""
    reader = _Reader(payload)
    tag = chr(reader.u8())

    if tag == "B":
        message: ProtocolMessage = Begin(reader.u64(), reader.i64(), reader.u32())
    elif tag == "C":
        message = Commit(reader.u8(), reader.u64(), reader.u64(), reader.i64())
    elif tag == "R":
        relation_id = reader.u32()
        namespace = reader.cstring()
        name = reader.cstring()
        replica_identity = chr(reader.u8())
        columns = tuple(
            Column(
                name=reader.cstring(),
                type_oid=reader.u32(),
                type_modifier=reader.i32(),
                is_key=bool(flags & 1),
            )
            for flags in (reader.u8() for _ in range(reader.u16()))
        )
        message = Relation(relation_id, namespace, name, replica_identity, columns)
    elif tag == "I":
        relation_id = reader.u32()
        if chr(reader.u8()) != "N":
            raise LogicalReplicationError("insert message is missing its new tuple")
        message = Insert(relation_id, reader.tuple_data())
    elif tag == "U":
        relation_id = reader.u32()
        marker = chr(reader.u8())
        old_kind: str | None = None
        old: TupleData | None = None
        if marker in {"K", "O"}:
            old_kind = "key" if marker == "K" else "old"
            old = reader.tuple_data()
            marker = chr(reader.u8())
        if marker != "N":
            raise LogicalReplicationError("update message is missing its new tuple")
        message = Update(relation_id, old_kind, old, reader.tuple_data())
    elif tag == "D":
        relation_id = reader.u32()
        marker = chr(reader.u8())
        if marker not in {"K", "O"}:
            raise LogicalReplicationError("delete message is missing its old tuple")
        message = Delete(relation_id, "key" if marker == "K" else "old", reader.tuple_data())
    elif tag == "T":
        count = reader.u32()
        options = reader.u8()
        message = Truncate(tuple(reader.u32() for _ in range(count)), options)
    elif tag == "O":
        message = Origin(reader.u64(), reader.cstring())
    elif tag == "Y":
        message = Type(reader.u32(), reader.cstring(), reader.cstring())
    elif tag == "M":
        transactional = reader.u8()
        if transactional not in (0, 1):
            raise LogicalReplicationError("invalid logical-message transactional flag")
        lsn = reader.u64()
        prefix = reader.cstring()
        size = reader.u32()
        message = LogicalMessage(bool(transactional), lsn, prefix, reader._take(size))
    else:
        raise LogicalReplicationError("unsupported pgoutput protocol-v1 message")

    reader.finish()
    return message


def parse_transactions(messages: Iterable[bytes | bytearray | memoryview]) -> Iterator[Transaction]:
    """Group complete transactions and require known relations for row events."""
    relations: dict[int, Relation] = {}
    begin: Begin | None = None
    events: list[ProtocolMessage] = []

    for raw in messages:
        message = parse_message(raw)
        if isinstance(message, Relation):
            relations[message.relation_id] = message
            if begin is not None:
                events.append(message)
            continue
        if isinstance(message, Type) and begin is None:
            # Type catalog messages are metadata; row values are decoded using
            # the target relation's text I/O and do not need a type cache.
            continue
        if isinstance(message, Begin):
            if begin is not None:
                raise LogicalReplicationError("nested pgoutput transaction")
            begin = message
            events = []
            continue
        if isinstance(message, Commit):
            if begin is None:
                raise LogicalReplicationError("commit without pgoutput begin")
            yield Transaction(begin, tuple(events), tuple(relations.values()), message)
            begin = None
            events = []
            continue
        if isinstance(message, (Insert, Update, Delete)):
            if message.relation_id not in relations:
                raise LogicalReplicationError("row change has no relation metadata")
        if isinstance(message, Truncate):
            if any(relation_id not in relations for relation_id in message.relation_ids):
                raise LogicalReplicationError("truncate has no relation metadata")
        if begin is None:
            raise LogicalReplicationError("transactional pgoutput message is outside a transaction")
        events.append(message)

    if begin is not None:
        raise LogicalReplicationError("incomplete pgoutput transaction")


def parse_lsn(value: str) -> int:
    """Convert PostgreSQL's X/Y LSN representation into an unsigned integer."""
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{1,8}/[0-9a-fA-F]{1,8}", value):
        raise ValueError("invalid PostgreSQL LSN")
    high, low = (int(part, 16) for part in value.split("/"))
    return (high << 32) | low


def format_lsn(value: int) -> str:
    if type(value) is not int or not 0 <= value <= 0xFFFFFFFFFFFFFFFF:
        raise ValueError("invalid PostgreSQL LSN")
    return f"{value >> 32:X}/{value & 0xFFFFFFFF:X}"
