from __future__ import annotations

import importlib.util
from pathlib import Path
import struct
import sys

import pytest


sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "deploy"))
try:
    logical = importlib.import_module("core_backup.logical_replication")
    logical_replay = importlib.import_module("core_backup.logical_replay")
finally:
    sys.path.pop(0)


def u8(value: int) -> bytes:
    return struct.pack("!B", value)


def u16(value: int) -> bytes:
    return struct.pack("!H", value)


def u32(value: int) -> bytes:
    return struct.pack("!I", value)


def i32(value: int) -> bytes:
    return struct.pack("!i", value)


def u64(value: int) -> bytes:
    return struct.pack("!Q", value)


def i64(value: int) -> bytes:
    return struct.pack("!q", value)


def cstring(value: str) -> bytes:
    return value.encode("utf-8") + b"\0"


def tuple_data(*fields: tuple[str, bytes | None]) -> bytes:
    result = [u16(len(fields))]
    for kind, value in fields:
        result.append(kind.encode("ascii"))
        if kind in {"t", "b"}:
            assert value is not None
            result.extend((i32(len(value)), value))
        else:
            assert kind in {"n", "u"} and value is None
    return b"".join(result)


def relation_message() -> bytes:
    return b"".join((
        b"R", u32(42), cstring("public"), cstring("entries"), b"d", u16(2),
        u8(1), cstring("id"), u32(2950), i32(-1),
        u8(0), cstring("body"), u32(25), i32(-1),
    ))


def begin_message(xid: int = 9) -> bytes:
    return b"B" + u64(100) + i64(123456) + u32(xid)


def commit_message() -> bytes:
    return b"C" + u8(0) + u64(101) + u64(102) + i64(123457)


def test_pgoutput_v1_relation_and_transaction_are_decoded_without_copying_values():
    relation = logical.parse_message(relation_message())
    assert relation == logical.Relation(
        relation_id=42,
        namespace="public",
        name="entries",
        replica_identity="d",
        columns=(
            logical.Column("id", 2950, -1, True),
            logical.Column("body", 25, -1, False),
        ),
    )

    body = "对话正文".encode()
    row = b"I" + u32(42) + b"N" + tuple_data(("t", b"row-1"), ("t", body))
    transactions = list(logical.parse_transactions((
        relation_message(), begin_message(), row, commit_message(),
    )))
    assert len(transactions) == 1
    assert transactions[0].begin.xid == 9
    event = transactions[0].messages[-1]
    assert isinstance(event, logical.Insert)
    assert event.relation_id == 42
    assert [field.kind for field in event.new.fields] == ["text", "text"]
    assert event.new.fields[1].value.tobytes() == body


def test_pgoutput_update_delete_and_truncate_preserve_key_and_unchanged_fields():
    update = logical.parse_message(
        b"U" + u32(42) + b"K" + tuple_data(("t", b"row-1"), ("n", None))
        + b"N" + tuple_data(("t", b"row-1"), ("u", None))
    )
    assert update == logical.Update(
        42, "key",
        logical.TupleData((
            logical.TupleField("text", memoryview(b"row-1")),
            logical.TupleField("null", None),
        )),
        logical.TupleData((
            logical.TupleField("text", memoryview(b"row-1")),
            logical.TupleField("unchanged", None),
        )),
    )

    delete = logical.parse_message(
        b"D" + u32(42) + b"K" + tuple_data(("t", b"row-1"), ("n", None))
    )
    assert delete == logical.Delete(
        42, "key", logical.TupleData((
            logical.TupleField("text", memoryview(b"row-1")),
            logical.TupleField("null", None),
        ))
    )
    truncate = logical.parse_message(b"T" + u32(2) + u8(3) + u32(42) + u32(43))
    assert truncate == logical.Truncate((42, 43), 3)


def test_pgoutput_binary_null_and_logical_message_fields_are_bounded_views():
    binary = b"\x00\xffbinary"
    message = b"I" + u32(42) + b"N" + tuple_data(
        ("b", binary), ("n", None), ("t", b"text"),
    )
    parsed = logical.parse_message(message)
    assert isinstance(parsed, logical.Insert)
    assert parsed.new.fields[0].kind == "binary"
    assert parsed.new.fields[0].value.tobytes() == binary
    assert parsed.new.fields[1] == logical.TupleField("null", None)

    payload = b"\x00raw"
    parsed_message = logical.parse_message(
        b"M" + u8(0) + u64(55) + cstring("backup-note") + u32(len(payload)) + payload
    )
    assert parsed_message == logical.LogicalMessage(False, 55, "backup-note", memoryview(payload))


@pytest.mark.parametrize("payload", [
    b"",
    b"?unsupported",
    b"B" + u64(1),
    b"I" + u32(42) + b"X",
    b"I" + u32(42) + b"N" + u16(1) + b"t" + i32(-1),
    relation_message() + b"trailing",
])
def test_malformed_or_unsupported_pgoutput_fails_closed(payload):
    with pytest.raises(logical.LogicalReplicationError):
        logical.parse_message(payload)


@pytest.mark.parametrize("messages", [
    (commit_message(),),
    (begin_message(), begin_message()),
    (begin_message(), b"I" + u32(42) + b"N" + tuple_data(("t", b"orphan")), commit_message()),
    (relation_message(), begin_message(), b"I" + u32(42) + b"N" + tuple_data(("t", b"row"))),
])
def test_transaction_stream_rejects_invalid_boundaries_and_unmapped_relations(messages):
    with pytest.raises(logical.LogicalReplicationError):
        list(logical.parse_transactions(messages))


def test_lsn_format_round_trip_and_rejects_non_unsigned_64_bit_values():
    value = 0x123456789ABCDEF0
    formatted = logical.format_lsn(value)
    assert formatted == "12345678/9ABCDEF0"
    assert logical.parse_lsn(formatted) == value
    for invalid in ("", "1", "1/2/3", "-1/0", "100000000/0"):
        with pytest.raises(ValueError):
            logical.parse_lsn(invalid)
    for invalid in (-1, 1 << 64, True):
        with pytest.raises(ValueError):
            logical.format_lsn(invalid)


def test_replay_builds_parameterized_insert_update_delete_and_uses_key_columns():
    relation = logical.parse_message(relation_message())
    insert = logical.Insert(
        42,
        logical.TupleData((
            logical.TupleField("text", memoryview(b"entry-1")),
            logical.TupleField("text", memoryview(b"safe value'; DROP TABLE users; --")),
        )),
    )
    update = logical.Update(
        42,
        "key",
        logical.TupleData((logical.TupleField("text", memoryview(b"entry-1")), logical.TupleField("null", None))),
        logical.TupleData((
            logical.TupleField("text", memoryview(b"entry-2")),
            logical.TupleField("unchanged", None),
        )),
    )
    delete = logical.Delete(
        42, "key", logical.TupleData((logical.TupleField("text", memoryview(b"entry-2")), logical.TupleField("null", None)))
    )
    transaction = logical.Transaction(
        logical.Begin(100, 1, 9),
        (relation, insert, update, delete),
        (relation,),
        logical.Commit(0, 101, 102, 2),
    )

    statements = logical_replay.transaction_statements(transaction, {"entries"})
    assert len(statements) == 3
    assert statements[0][0].startswith(
        'INSERT INTO "public"."entries" ("id", "body") OVERRIDING SYSTEM VALUE VALUES (%s, %s)'
    )
    assert statements[0][1] == ("entry-1", "safe value'; DROP TABLE users; --")
    assert statements[1] == (
        'UPDATE "public"."entries" SET "id" = %s WHERE "id" IS NOT DISTINCT FROM %s',
        ("entry-2", "entry-1"),
    )
    assert statements[2] == (
        'DELETE FROM "public"."entries" WHERE "id" IS NOT DISTINCT FROM %s',
        ("entry-2",),
    )


def test_replay_rejects_outside_allowlist_unknown_binary_and_unidentifiable_updates():
    relation = logical.parse_message(relation_message())
    insert = logical.Insert(
        42, logical.TupleData((
            logical.TupleField("text", memoryview(b"id")),
            logical.TupleField("binary", memoryview(b"\x00")),
        )),
    )
    transaction = logical.Transaction(
        logical.Begin(1, 1, 1), (insert,), (relation,), logical.Commit(0, 2, 3, 2)
    )
    with pytest.raises(logical.LogicalReplicationError, match="allowlist"):
        logical_replay.transaction_statements(transaction, {"other_table"})
    with pytest.raises(logical.LogicalReplicationError, match="binary"):
        logical_replay.transaction_statements(transaction, {"entries"})

    no_key_relation = logical.Relation(
        90, "public", "no_key", "n", (logical.Column("body", 25, -1, False),)
    )
    unidentifiable = logical.Transaction(
        logical.Begin(1, 1, 1),
        (logical.Update(
            90, None, None,
            logical.TupleData((logical.TupleField("text", memoryview(b"new")),)),
        ),),
        (no_key_relation,),
        logical.Commit(0, 2, 3, 2),
    )
    with pytest.raises(logical.LogicalReplicationError, match="replica-identity key"):
        logical_replay.transaction_statements(unidentifiable, {"no_key"})


class _Result:
    rowcount = 1

    def __init__(self, row=None):
        self.row = row

    def fetchone(self):
        return self.row


class _TransactionContext:
    def __init__(self, connection):
        self.connection = connection

    def __enter__(self):
        self.checkpoint = self.connection.checkpoint
        self.statement_count = len(self.connection.statements)
        return self

    def __exit__(self, kind, value, traceback):
        if kind is not None:
            self.connection.checkpoint = self.checkpoint
            del self.connection.statements[self.statement_count:]


class _Connection:
    def __init__(self):
        self.checkpoint = None
        self.statements = []

    def transaction(self):
        return _TransactionContext(self)

    def execute(self, statement, parameters=()):
        self.statements.append((statement, parameters))
        if statement.startswith("SELECT last_lsn"):
            return _Result(None if self.checkpoint is None else (self.checkpoint,))
        if statement.startswith('INSERT INTO "chat_reader_backup"'):
            self.checkpoint = parameters[0]
        return _Result()


def test_replay_checkpoint_is_idempotent_and_commits_with_the_transaction():
    relation = logical.parse_message(relation_message())
    transaction = logical.Transaction(
        logical.Begin(100, 1, 9),
        (logical.Insert(
            42,
            logical.TupleData((
                logical.TupleField("text", memoryview(b"entry")),
                logical.TupleField("text", memoryview(b"body")),
            )),
        ),),
        (relation,),
        logical.Commit(0, 101, 102, 2),
    )
    connection = _Connection()

    assert logical_replay.apply_transaction(connection, transaction, {"entries"}) is True
    first_count = len(connection.statements)
    assert connection.checkpoint == "0/65"
    assert logical_replay.apply_transaction(connection, transaction, {"entries"}) is False
    assert len(connection.statements) == first_count + 1  # only the checkpoint lookup
