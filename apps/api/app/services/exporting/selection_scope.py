"""Scoped selection limits and bounded SQL parameters. Safe inside read-only export snapshots."""
import json
import uuid

from sqlalchemy import Uuid, any_, bindparam, func, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.sql.selectable import SelectBase


def product_quota(db, owner, key):
    from app.services.feature_policies import scoped_policy

    return scoped_policy(db, owner, initialize=False)[key]


def check_export_selection(db, owner, ids):
    if ids:
        from app.services.exporting.export_service import ExportError

        cap = product_quota(db, owner, "export_selected_count")
        if cap and len(ids) > cap:
            raise ExportError(
                f"Select at most {cap} messages or export the whole conversation.", 422
            )


def uuid_members(db, column, ids):
    # One typed parameter for long explicit selections, without losing DB ordering,
    # ownership predicates or join semantics. SQLite stores SQLAlchemy UUIDs as hex.
    if isinstance(ids, SelectBase) or len(ids) <= 500:
        return column.in_(ids)
    if db.get_bind().dialect.name == "postgresql":
        return column == any_(
            bindparam(None, list(ids), type_=ARRAY(Uuid(as_uuid=True)))
        )
    if db.get_bind().dialect.name == "sqlite":
        data = json.dumps(
            [i.hex if isinstance(i, uuid.UUID) else uuid.UUID(str(i)).hex for i in ids]
        )
        rows = func.json_each(data).table_valued("value")
        return column.in_(select(rows.c.value))
    return column.in_(ids)
