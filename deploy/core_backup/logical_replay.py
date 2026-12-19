"""Apply one complete pgoutput transaction to an isolated restore database."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from .logical_replication import (
    Delete,
    Insert,
    LogicalMessage,
    LogicalReplicationError,
    Origin,
    Relation,
    Transaction,
    Truncate,
    Type,
    Update,
    format_lsn,
    parse_lsn,
)


CHECKPOINT_SCHEMA = "chat_reader_backup"
CHECKPOINT_TABLE = "replay_checkpoint"


def _identifier(value: str) -> str:
    if not value or "\x00" in value:
        raise LogicalReplicationError("invalid SQL identifier in pgoutput relation")
    return '"' + value.replace('"', '""') + '"'


def _relation_name(relation: Relation, allowed_tables: frozenset[str]) -> str:
    if relation.namespace != "public" or relation.name not in allowed_tables:
        raise LogicalReplicationError("pgoutput relation is outside the backup table allowlist")
    return f"{_identifier(relation.namespace)}.{_identifier(relation.name)}"


def _parameter(field: Any) -> str | None:
    if field.kind == "null":
        return None
    if field.kind == "unchanged":
        raise LogicalReplicationError("unchanged value is not valid for an insert or key")
    if field.kind == "binary":
        raise LogicalReplicationError("binary pgoutput values are not enabled")
    if field.kind != "text" or field.value is None:
        raise LogicalReplicationError("invalid pgoutput value")
    try:
        return field.value.tobytes().decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise LogicalReplicationError("invalid UTF-8 in text-format pgoutput value") from exc


def _where(columns, values) -> tuple[str, tuple[str | None, ...]]:
    if len(columns) != len(values) or not columns:
        raise LogicalReplicationError("pgoutput row identity does not match relation metadata")
    predicates = []
    parameters = []
    for column, value in zip(columns, values):
        predicates.append(f"{_identifier(column.name)} IS NOT DISTINCT FROM %s")
        parameters.append(_parameter(value))
    return " AND ".join(predicates), tuple(parameters)


def transaction_statements(
    transaction: Transaction,
    allowed_tables: Iterable[str],
) -> tuple[tuple[str, tuple[str | None, ...]], ...]:
    """Validate and translate one transaction; all values remain parameters."""
    allowed = frozenset(allowed_tables)
    relations = {relation.relation_id: relation for relation in transaction.relations}
    statements: list[tuple[str, tuple[str | None, ...]]] = []

    for message in transaction.messages:
        if isinstance(message, Relation):
            relations[message.relation_id] = message
            _relation_name(message, allowed)
            continue
        if isinstance(message, (Origin, Type)):
            continue
        if isinstance(message, LogicalMessage):
            raise LogicalReplicationError("logical messages are not part of the core-data backup contract")
        if isinstance(message, Truncate):
            raise LogicalReplicationError("TRUNCATE is not supported in incremental restore")

        relation = relations.get(message.relation_id)
        if relation is None:
            raise LogicalReplicationError("row change has no relation metadata")
        table = _relation_name(relation, allowed)
        columns = relation.columns

        if isinstance(message, Insert):
            if len(message.new.fields) != len(columns):
                raise LogicalReplicationError("insert tuple does not match relation column count")
            values = tuple(_parameter(field) for field in message.new.fields)
            names = ", ".join(_identifier(column.name) for column in columns)
            placeholders = ", ".join("%s" for _ in columns)
            statements.append((
                f"INSERT INTO {table} ({names}) OVERRIDING SYSTEM VALUE VALUES ({placeholders})",
                values,
            ))
        elif isinstance(message, Update):
            if len(message.new.fields) != len(columns):
                raise LogicalReplicationError("update tuple does not match relation column count")
            assignments = []
            values: list[str | None] = []
            for column, field in zip(columns, message.new.fields):
                if field.kind == "unchanged":
                    continue
                assignments.append(f"{_identifier(column.name)} = %s")
                values.append(_parameter(field))
            if not assignments:
                continue
            if message.old is None:
                key_columns = tuple(column for column in columns if column.is_key)
                if not key_columns:
                    raise LogicalReplicationError("update has no replica-identity key")
                key_values = tuple(
                    field for column, field in zip(columns, message.new.fields) if column.is_key
                )
                if len(key_values) != len(key_columns):
                    raise LogicalReplicationError("update key does not match relation metadata")
            elif message.old_kind == "key":
                key_columns = tuple(column for column in columns if column.is_key)
                if len(message.old.fields) != len(columns):
                    raise LogicalReplicationError("replica-identity tuple does not match relation column count")
                key_values = tuple(
                    field for column, field in zip(columns, message.old.fields) if column.is_key
                )
            else:
                key_columns = columns
                key_values = message.old.fields
            where_sql, key_params = _where(key_columns, key_values)
            statements.append((
                f"UPDATE {table} SET {', '.join(assignments)} WHERE {where_sql}",
                tuple(values) + key_params,
            ))
        elif isinstance(message, Delete):
            if message.old_kind == "key":
                key_columns = tuple(column for column in columns if column.is_key)
                if len(message.old.fields) != len(columns):
                    raise LogicalReplicationError("replica-identity tuple does not match relation column count")
                key_values = tuple(
                    field for column, field in zip(columns, message.old.fields) if column.is_key
                )
            else:
                key_columns = columns
                key_values = message.old.fields
            where_sql, values = _where(key_columns, key_values)
            statements.append((f"DELETE FROM {table} WHERE {where_sql}", values))
        else:
            raise LogicalReplicationError("unsupported row change in pgoutput transaction")

    return tuple(statements)


def ensure_checkpoint(connection: Any) -> None:
    """Create restore-only idempotency state; never call against the live source DB."""
    schema = _identifier(CHECKPOINT_SCHEMA)
    table = _identifier(CHECKPOINT_TABLE)
    connection.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
    connection.execute(
        f"CREATE TABLE IF NOT EXISTS {schema}.{table} ("
        "singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton), "
        "last_lsn pg_lsn NOT NULL)"
    )


def applied_checkpoint(connection: Any) -> str | None:
    row = connection.execute(
        f"SELECT last_lsn::text FROM {_identifier(CHECKPOINT_SCHEMA)}."
        f"{_identifier(CHECKPOINT_TABLE)} WHERE singleton = true"
    ).fetchone()
    return None if row is None else str(row[0])


def apply_transaction(
    connection: Any,
    transaction: Transaction,
    allowed_tables: Iterable[str],
) -> bool:
    """Apply exactly once; the replay checkpoint commits atomically with row changes."""
    commit_lsn = format_lsn(transaction.commit.commit_lsn)
    statements = transaction_statements(transaction, allowed_tables)
    with connection.transaction():
        previous = applied_checkpoint(connection)
        if previous is not None:
            if parse_lsn(previous) >= transaction.commit.commit_lsn:
                return False
        for statement, parameters in statements:
            if connection.execute(statement, parameters).rowcount != 1:
                raise LogicalReplicationError("unexpected row count during logical restore")
        connection.execute(
            f"INSERT INTO {_identifier(CHECKPOINT_SCHEMA)}.{_identifier(CHECKPOINT_TABLE)} "
            "(singleton, last_lsn) VALUES (true, %s::pg_lsn) "
            "ON CONFLICT (singleton) DO UPDATE SET last_lsn = EXCLUDED.last_lsn",
            (commit_lsn,),
        )
    return True
