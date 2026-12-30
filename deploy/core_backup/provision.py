"""One-time host DBA setup for a new, dedicated logical backup login."""
from __future__ import annotations

import argparse
import os
import re

import psycopg
from psycopg import sql

from .capture import CORE, catalog, publication
from .storage import BackupError, require


def provision(db, name, password):
    from .__main__ import install

    require(re.fullmatch('[a-z][a-z0-9_]{1,38}', name) and password.strip(), 'invalid_config')
    with db.transaction():
        db.execute("SET LOCAL search_path=pg_catalog")
        db.execute("SET LOCAL lock_timeout='5s'")
        db.execute("SELECT pg_advisory_xact_lock(hashtext('reader:role-provisioning'))")
        database, oid = db.execute('SELECT datname,oid FROM pg_database WHERE datname=current_database()').fetchone()
        require(database not in {'postgres', 'template0', 'template1'}, 'dedicated_database_required')
        marker = f'chat-reader:database:{oid}:v1'
        schema = catalog(db)
        actor = db.execute("""SELECT shobj_description(oid,'pg_authid') FROM pg_roles
                              WHERE rolname='reader_api'""").fetchone()
        require(actor == (marker,), 'managed_api_required')
        found = db.execute("""SELECT shobj_description(oid,'pg_authid'), rolcanlogin AND rolreplication
            AND NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolbypassrls OR
                     EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid))
            FROM pg_roles r WHERE rolname='reader_backup'""").fetchone()
        owner = db.execute("""SELECT pg_get_userbyid(nspowner) FROM pg_namespace
                              WHERE nspname='chat_reader_backup'""").fetchone()
        if not found:
            require(not owner, 'existing_backup_requires_review')
            verifier = db.pgconn.encrypt_password(password.encode(), b'reader_backup', b'scram-sha-256')
            db.execute(sql.SQL('CREATE ROLE reader_backup LOGIN REPLICATION NOINHERIT NOSUPERUSER '
                               'NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD {}').format(
                sql.Literal(verifier.decode('ascii'))))
            db.execute(sql.SQL('COMMENT ON ROLE reader_backup IS {}').format(sql.Literal(marker)))
            db.execute('CREATE SCHEMA chat_reader_backup AUTHORIZATION reader_backup')
        else:
            require(found == (marker, True) and owner == ('reader_backup',), 'unsafe_backup_role')
        db.execute(sql.SQL('GRANT CONNECT ON DATABASE {} TO reader_backup').format(sql.Identifier(database)))
        db.execute('GRANT USAGE ON SCHEMA public TO reader_backup')
        db.execute(sql.SQL('GRANT SELECT ON {} TO reader_backup').format(
            sql.SQL(',').join(sql.Identifier('public', t) for t in sorted(CORE | {'alembic_version'}))))
        db.execute('GRANT SELECT ON SEQUENCE public.instance_access_settings_id_seq,'
                   'public.instance_feature_policies_id_seq TO reader_backup')
        db.execute('GRANT EXECUTE ON FUNCTION pg_catalog.pg_control_system() TO reader_backup')
        require(not db.execute("""SELECT 1 FROM pg_class WHERE relnamespace='public'::regnamespace
            AND relkind IN ('r','p') AND (has_table_privilege('reader_backup',oid,'TRUNCATE,DELETE,TRIGGER')
            OR has_any_column_privilege('reader_backup',oid,'INSERT,UPDATE,REFERENCES')
            OR (NOT relname=ANY(%s) AND has_any_column_privilege('reader_backup',oid,'SELECT')))""",
            (sorted(CORE | {'alembic_version'}),)).fetchone(), 'unsafe_backup_role')
        require(not db.execute("""SELECT has_database_privilege('reader_backup',current_database(),'CREATE')
            OR has_schema_privilege('reader_backup','public','CREATE')""").fetchone()[0], 'unsafe_backup_role')
        present = db.execute("SELECT 1 FROM pg_publication WHERE pubname=%s", (name,)).fetchone()
        require(not db.execute("""SELECT 1 FROM pg_replication_slots WHERE slot_name=%s
            AND (database IS DISTINCT FROM current_database() OR plugin IS DISTINCT FROM 'pgoutput' OR NOT %s)""",
            (name, bool(present))).fetchone(), 'slot_conflict')
        publication(db, name, schema, not present)
        db.execute('SET LOCAL ROLE reader_backup')
        install(db)
        db.execute('GRANT USAGE ON SCHEMA chat_reader_backup TO reader_api')
        db.execute('GRANT SELECT, UPDATE(requested) ON chat_reader_backup.control TO reader_api')
        db.execute('RESET ROLE')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--name', required=True)
    args = parser.parse_args()
    try:
        secret = os.environ['READER_BACKUP_DB_PASSWORD']
        require(secret != os.environ.get('PGPASSWORD'), 'invalid_config')
        with psycopg.connect(autocommit=True, connect_timeout=10) as connection:
            provision(connection, args.name, secret)
        with psycopg.connect(user='reader_backup', password=secret, connect_timeout=10) as connection:
            require(connection.execute('SELECT current_user').fetchone() == ('reader_backup',), 'wrong_role')
    except BackupError as exc:
        raise SystemExit(str(exc)) from None
    except Exception as exc:
        raise SystemExit(f'Backup role setup failed ({type(exc).__name__}).') from None
    print('Backup role and publication prepared. No replication slot was created or advanced.')
