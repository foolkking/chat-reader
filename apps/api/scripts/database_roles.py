"""One-shot DBA preflight/bootstrap. No passwords in arguments or printed errors."""
from __future__ import annotations

import argparse
import os

import psycopg
from psycopg import sql
from sqlalchemy.engine import make_url

from app.core.database_roles import (
    API, MIGRATOR, ROLES, TABLES, WORKER, catalog, check_boundaries, check_role, check_session,
    require, role_marker, validate_catalog,
)


def credentials(env):
    values = {API: env["READER_API_DB_PASSWORD"], WORKER: env["READER_WORKER_DB_PASSWORD"],
              MIGRATOR: env["PGPASSWORD"]}
    secrets = [*values.values(), env["POSTGRES_PASSWORD"]]
    require(len(set(secrets)) == len(secrets) and all(s.strip() and "\0" not in s for s in secrets),
            "missing_or_reused_database_password")
    require(env["POSTGRES_USER"] not in ROLES, "reserved_database_role")
    return values


def prepare(db, passwords, *, adopt=False, preview=False):
    """Only use in a dedicated database. A failed check rolls back all role and owner DDL."""
    with db.transaction():
        db.execute("SET LOCAL search_path=pg_catalog")
        db.execute("SET LOCAL lock_timeout='5s'")
        db.execute("SELECT pg_advisory_xact_lock(hashtext('reader:role-provisioning'))")
        admin, database = db.execute("SELECT current_user, current_database()").fetchone()
        require(admin not in ROLES and database not in {"postgres", "template0", "template1"},
                "dedicated_database_required")
        existing = {r for r in ROLES if check_role(db, r, allow_absent=True)}
        require(not existing or existing == set(ROLES), "incomplete_role_set")
        objects = catalog(db)
        if objects:
            validate_catalog(objects, {MIGRATOR} if existing else {admin})
            require(existing or adopt or preview, "explicit_adoption_required")
            require(db.execute("SELECT version_num FROM public.alembic_version").fetchall()
                    == [("20261219_0074",)], "unreviewed_schema")
        else:
            require(not adopt, "empty_database")
        require(not db.execute("""
            SELECT 1 FROM pg_namespace n, LATERAL aclexplode(n.nspacl) acl
            WHERE n.nspname='public' AND acl.grantee=0 AND acl.privilege_type='CREATE'
        """).fetchone(), "public_schema_writable")
        if preview:
            if existing:
                check_boundaries(db)
            return "managed" if existing else "adoption_required" if objects else "empty"
        if not existing:
            for name in ROLES:
                # Send a SCRAM verifier to PostgreSQL, never interpolate a plaintext secret into DDL.
                verifier = db.pgconn.encrypt_password(passwords[name].encode(), name.encode(), b"scram-sha-256")
                db.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                                   "NOREPLICATION NOBYPASSRLS NOINHERIT PASSWORD {}").format(
                    sql.Identifier(name), sql.Literal(verifier.decode("ascii"))))
                db.execute(sql.SQL("COMMENT ON ROLE {} IS {}").format(sql.Identifier(name), sql.Literal(role_marker(db))))
        db.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO reader_api,reader_worker,reader_migrator")
                   .format(sql.Identifier(database)))
        db.execute("GRANT USAGE ON SCHEMA public TO reader_api,reader_worker,reader_migrator")
        db.execute("GRANT CREATE ON SCHEMA public TO reader_migrator")
        db.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public")
        require(db.execute("SELECT extnamespace='public'::regnamespace FROM pg_extension WHERE extname='pg_trgm'")
                .fetchone() == (True,), "unexpected_extension_schema")
        # PG16 allows PUBLIC to read cluster identity even for an otherwise
        # unprivileged login. Scope this change to the dedicated Reader database.
        db.execute("REVOKE EXECUTE ON FUNCTION pg_catalog.pg_control_system() FROM PUBLIC")
        for role in ROLES:
            check_role(db, role)
        if objects and not existing:
            for table in sorted(TABLES):
                db.execute(sql.SQL("ALTER TABLE {} OWNER TO reader_migrator").format(sql.Identifier("public", table)))
            # ALTER TABLE also transfers its owned serial sequences.
            validate_catalog(catalog(db), {MIGRATOR})
        if db.execute("SELECT to_regclass('chat_reader_backup.control')").fetchone()[0]:
            require(db.execute("""SELECT has_function_privilege(relowner,'pg_control_system()','EXECUTE')
                                  FROM pg_class WHERE oid='chat_reader_backup.control'::regclass""")
                    .fetchone() == (True,), "existing_backup_needs_control_grant")
            db.execute("GRANT USAGE ON SCHEMA chat_reader_backup TO reader_api")
            db.execute("GRANT SELECT,UPDATE(requested) ON chat_reader_backup.control TO reader_api")
        check_boundaries(db)
    return "prepared"


def run(command, env):
    passwords = credentials(env)
    url = make_url(env["DATABASE_URL"])
    require(url.username == MIGRATOR and url.password is None and url.host and url.database and not url.query,
            "invalid_migration_target")
    target = dict(host=url.host, port=url.port or 5432, dbname=url.database, connect_timeout=10, autocommit=True)
    with psycopg.connect(**target, user=env["POSTGRES_USER"], password=env["POSTGRES_PASSWORD"]) as db:
        result = prepare(db, passwords, adopt=command == "adopt", preview=command == "check")
    if result in {"prepared", "managed"}:
        for role, password in passwords.items():
            with psycopg.connect(**target, user=role, password=password) as connection:
                check_session(connection, role)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("check", "prepare", "adopt"))
    args = parser.parse_args()
    try:
        print(run(args.command, os.environ))
    except (KeyError, ValueError):
        raise SystemExit("Missing or invalid database role configuration.") from None
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None
    except Exception as exc:
        raise SystemExit(f"Database provisioning failed ({type(exc).__name__}).") from None
