"""Serialize metadata placement and newly appended ranks for one account."""
import hashlib
from itertools import islice

from sqlalchemy import bindparam, func, text, update
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.exc import OperationalError

from app.services.exporting.selection_scope import uuid_members


def _directory_changed():
    # Creating a conversation in a worker also takes this module's ordering
    # lock. Only the interactive reorder path needs an HTTP response.
    from fastapi import HTTPException

    return HTTPException(409, "Directory is changing. Refresh before reordering.")


def manual_append_step(navigation, scope, override=None):
    """Choose the visible tail, including legacy reversed manual views."""
    order = override or (navigation or {}).get(scope) or {}
    return -1024 if order.get("mode") == "custom" and order.get("direction") == "desc" else 1024


def lock_navigation_order(connection, owner_user_id, *, nowait=False):
    if connection.dialect.name == "postgresql":
        owner = str(owner_user_id or "2dfb6c9e-4b25-4f67-9f5e-4b87f1d8ad01")
        key = int.from_bytes(hashlib.sha256(f"navigation-order:{owner}".encode()).digest()[:8], "big", signed=True)
        if nowait:
            if not connection.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": key}):
                raise _directory_changed()
        else:
            connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})


def replace_order(db, scoped_query, identity, rank, selection, missing, *guards):
    """Validate and lock the entire owned selection before changing any rank."""
    desired = {key: index for index, key in enumerate(selection)}
    expected = len(desired)
    rows = (scoped_query.with_entities(identity, rank)
            .filter(uuid_members(db, identity, desired.keys()))
            .order_by(identity).with_for_update(nowait=True))
    matched = 0
    try:
        for key, value in rows.yield_per(1024):
            matched += 1
            if desired[key] == value:
                del desired[key]
    except OperationalError as exc:
        if getattr(exc.orig, "sqlstate", None) != "55P03":
            raise
        db.rollback()
        raise _directory_changed() from exc
    if matched != expected:
        from fastapi import HTTPException

        raise HTTPException(404, missing)
    write_ranks(db, identity, rank, desired.items(), *guards)


def write_ranks(db, identity, rank, changes, *guards):
    """Update metadata under the caller's navigation and row locks, in one transaction."""
    pairs = iter(changes)
    table = rank.class_.__table__
    statement = update(table).where(*guards)
    postgres = db.get_bind().dialect.name == "postgresql"
    if postgres:
        source = func.unnest(
            bindparam("keys", type_=ARRAY(identity.type)),
            bindparam("ranks", type_=ARRAY(rank.type)),
        ).table_valued("item_id", "new_rank").render_derived()
        statement = statement.where(identity == source.c.item_id).values({rank.key: source.c.new_rank})
    else:
        statement = statement.where(identity == bindparam("item_id")).values({rank.key: bindparam("new_rank")})
    while batch := list(islice(pairs, 1024)):
        if postgres:
            params = {"keys": [key for key, _ in batch], "ranks": [value for _, value in batch]}
        else:
            params = [{"item_id": key, "new_rank": value} for key, value in batch]
        result = db.execute(statement, params)
        if result.supports_sane_multi_rowcount() and result.rowcount != len(batch):
            raise _directory_changed()
