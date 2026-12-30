"""Run only on the dedicated logical-replication shard, via verify_core_backup.py."""
import io
import os
from pathlib import Path
import secrets
import subprocess
import sys
import uuid

from fastapi import UploadFile
import psycopg
from psycopg import sql
import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.api.routes.imports import preview_import
from app.core.config import get_settings
from app.core.database_roles import API, WORKER, MIGRATOR, ROLES, check_boundaries, check_role, check_session, role_marker
from app.models.import_record import ImportRecord
from app.services.adaptive_import.source_cleanup import cleanup_terminal_import_sources
from app.services.auth import verify_login_for_email, issue_session, authenticate_session
from app.services.core_backup_status import snapshot
from app.services.exporting.system_archive import create_system_archive
from app.services.import_queue import queue_import, claim_next_import, process_import
from app.services.ownership import OwnershipScope
from app.services.worker_liveness import register_worker
from core_backup import __main__ as cli, capture, storage
from core_backup.provision import provision
from scripts.database_roles import prepare, run
from test_system_archive_integrity import seed_archive_source


@pytest.fixture
def role_guard(request):
    """Drop only logins created for this disposable database, after its own teardown."""
    source = make_url(os.environ["DATABASE_URL"]).set(drivername="postgresql")
    assert os.environ.get("SETTINGS_POSTGRES_INTEGRATION") == "1"
    assert source.host in {"localhost", "127.0.0.1", "::1"}
    roles = [*ROLES, "reader_backup"]
    with psycopg.connect(source.render_as_string(hide_password=False), autocommit=True) as admin:
        assert admin.execute("SELECT rolname FROM pg_roles WHERE rolname=ANY(%s)", (roles,)).fetchall() == []
        marker = [None]

        def cleanup():
            with psycopg.connect(source.render_as_string(hide_password=False), autocommit=True) as conn:
                for name, label in conn.execute(
                    "SELECT rolname,shobj_description(oid,'pg_authid') FROM pg_roles WHERE rolname=ANY(%s)",
                    (roles,),
                ).fetchall():
                    assert marker[0] and label == marker[0]
                    conn.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(name)))

        request.addfinalizer(cleanup)
    return marker


@pytest.fixture
def managed_role_cluster(role_guard, isolated_schema):
    engine, migrate = isolated_schema
    url = engine.url.set(drivername="postgresql")
    assert url.database.startswith("settings_formats_")
    with psycopg.connect(url.render_as_string(hide_password=False), autocommit=True) as db:
        role_guard[0] = role_marker(db)
        yield db, url, migrate


def denied(db, *statements):
    for statement in statements:
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute(statement)


def check_operations(api, worker, env, root):
    settings = get_settings()
    factory = sessionmaker(bind=worker, autoflush=False)
    with Session(api) as session:
        principal = verify_login_for_email(session, env["ADMIN_EMAIL"], env["ADMIN_PASSWORD"])
        assert principal
        token, _ = issue_session(session, principal, settings)
        assert authenticate_session(session, token, settings)
        owner = principal.user_id
        assert snapshot(session) == {"state": "disabled"}
        body = b'{"metadata":{"powered_by":"ChatGPT Exporter"},"messages":[{"role":"Prompt","say":"Role drill"}]}'
        item = preview_import([UploadFile(io.BytesIO(body), filename="drill.json")], session, OwnershipScope(owner))
        item_id = uuid.UUID(str(item.import_id))
        queue_import(session.get(ImportRecord, item_id), session)
        session.commit()
    with factory() as session:
        register_worker(session, instance_id=uuid.uuid4())
        assert claim_next_import(session) == item_id
        session.commit()
    assert process_import(item_id, factory) is not None
    cleanup_terminal_import_sources(factory, root / "imports")
    with factory() as session:
        _, _, job, _ = seed_archive_source(session)
        artifact = create_system_archive(session, job_id=job.id, include_archived=True)
        session.commit()
        assert Path(artifact.storage_uri).is_file()
    return owner


@pytest.mark.parametrize("legacy", [False, True], ids=["empty", "adopt-0074"])
def test_database_role_cutover(managed_role_cluster, tmp_path, monkeypatch, legacy):
    db, url, migrate = managed_role_cluster
    slot = "cr_role_" + uuid.uuid4().hex[:16]
    root, assets = tmp_path / "blocks", tmp_path / "assets"
    root.mkdir()
    assets.mkdir()
    for key, name in (("ASSET", "assets"), ("IMPORT", "imports"), ("EXPORT", "exports")):
        monkeypatch.setenv(f"{key}_STORAGE_DIR", str(tmp_path / name))
    get_settings.cache_clear()
    store = storage.Store(root, slot, os.urandom(32))
    passwords = {r: secrets.token_hex(24) + ":@!/%#" for r in (*ROLES, "reader_backup")}
    migration = url.set(drivername="postgresql+psycopg", username=MIGRATOR)._replace(password=None)
    env = dict(os.environ, POSTGRES_USER=url.username, POSTGRES_PASSWORD=url.password,
               DATABASE_URL=migration.render_as_string(hide_password=False), READER_DATABASE_ROLE=MIGRATOR,
               PGPASSWORD=passwords[MIGRATOR], READER_API_DB_PASSWORD=passwords[API],
               READER_WORKER_DB_PASSWORD=passwords[WORKER], ADMIN_EMAIL="owner@example.test",
               ADMIN_PASSWORD=secrets.token_hex(20))

    def login(role):
        return url.set(username=role, password=passwords[role]).render_as_string(hide_password=False)

    def execute(*command):
        result = subprocess.run([sys.executable, "-m", *command], timeout=120, capture_output=True,
                                cwd=Path(__file__).resolve().parents[1], env=env)
        assert not any(p.encode() in result.stdout + result.stderr for p in passwords.values())
        assert result.returncode == 0, result.stderr[-1024:]

    api = create_engine(url.set(drivername="postgresql+psycopg", username=API, password=passwords[API]))
    worker = create_engine(url.set(drivername="postgresql+psycopg", username=WORKER, password=passwords[WORKER]))
    try:
        with pytest.raises(RuntimeError, match="unsafe_database_role"), db.transaction():
            db.execute("CREATE ROLE reader_worker NOLOGIN")
            prepare(db, passwords, preview=True)
        if legacy:
            migrate("head")
            db.execute("UPDATE users SET display_name='before cutover'")
            first = capture.capture(url.render_as_string(hide_password=False), store, assets)
            assert run("check", env) == "adoption_required"
            with pytest.raises(RuntimeError, match="explicit_adoption_required"):
                run("prepare", env)
            db.execute("CREATE TABLE public.foreign_table (n int)")
            with pytest.raises(RuntimeError, match="unexpected_database_objects"):
                run("adopt", env)
            db.execute("DROP TABLE public.foreign_table")
            with pytest.raises(RuntimeError, match="unsafe_table_privileges"), db.transaction():
                db.execute("GRANT SELECT ON public.auth_sessions TO PUBLIC")
                prepare(db, passwords, adopt=True)
            assert db.execute("SELECT count(*) FROM pg_roles WHERE rolname=ANY(%s)", (list(ROLES),)).fetchone() == (0,)
            assert db.execute("SELECT tableowner=current_user FROM pg_tables WHERE schemaname='public' "
                              "AND tablename='users'").fetchone() == (True,)
            assert run("adopt", env) == "prepared"
            assert db.execute("SELECT display_name FROM users WHERE role='ADMIN'").fetchone() == ("before cutover",)
            assert capture.slot_status(db, slot)[0] == first["end"]
        else:
            assert run("check", env) == "empty"
            with pytest.raises(RuntimeError, match="missing_or_reused"):
                run("prepare", dict(env, READER_API_DB_PASSWORD=passwords[WORKER]))
            assert run("prepare", env) == "prepared"
        execute("alembic", "upgrade", "head")
        execute("scripts.owner_auth", "ensure-configured")
        execute("alembic", "upgrade", "head")
        assert run("prepare", env) == "prepared"
        assert run("check", env) == "managed"
        owner = check_operations(api, worker, env, tmp_path)
        provision(db, slot, passwords["reader_backup"])
        provision(db, slot, passwords["reader_backup"])
        assert run("prepare", env) == "prepared"
        assert run("check", env) == "managed"
        with psycopg.connect(login("reader_backup"), autocommit=True) as host, Session(api) as session:
            cli.install(host)
            cli.publish(host, {"enabled": True, "state": "idle"})
            assert snapshot(session, actor=owner) == {"state": "queued"}
            assert host.execute("SELECT requested FROM chat_reader_backup.control").fetchone() == (True,)
            denied(host, "SELECT * FROM imports", "UPDATE users SET display_name=NULL WHERE false",
                   "CREATE SCHEMA forbidden", "SELECT * FROM auth_sessions")
        with psycopg.connect(login(MIGRATOR), autocommit=True) as migration_db:
            migration_db.execute("CREATE TABLE public.future_review (n int)")
        for name in (API, WORKER):
            with psycopg.connect(login(name), autocommit=True) as runtime:
                check_session(runtime, name)
                with pytest.raises(RuntimeError, match="identity_mismatch"):
                    check_session(runtime, MIGRATOR)
                denied(runtime, "SET ROLE reader_migrator", "CREATE ROLE forbidden",
                       "CREATE SCHEMA forbidden", "CREATE TABLE public.forbidden(n int)",
                       "ALTER TABLE public.messages ADD COLUMN forbidden int", "SELECT * FROM future_review",
                       "DELETE FROM alembic_version", "SELECT * FROM pg_control_system()",
                       "UPDATE chat_reader_backup.control SET status='{}'", "TRUNCATE public.auth_sessions")
                if name == WORKER:
                    denied(runtime, "SELECT * FROM auth_sessions", "SELECT * FROM chat_reader_backup.control",
                           "UPDATE extension_devices SET access_hash=NULL WHERE false",
                           "UPDATE auth_principals SET password_hash='forbidden' WHERE false")
                    runtime.execute("SELECT * FROM extension_devices FOR UPDATE")
                else:
                    denied(runtime, "UPDATE worker_runtime_states SET state='idle' WHERE false")
        db.execute("DROP TABLE public.future_review")
        with pytest.raises(RuntimeError, match="unsafe_table_privileges"), db.transaction():
            db.execute("GRANT SELECT ON auth_sessions TO PUBLIC")
            check_boundaries(db)
        with pytest.raises(RuntimeError, match="unsafe_database_role"), db.transaction():
            db.execute("GRANT pg_read_all_data TO reader_worker")
            check_role(db, WORKER)
        with pytest.raises(RuntimeError, match="unexpected_default_grant"), db.transaction():
            db.execute("ALTER DEFAULT PRIVILEGES FOR ROLE reader_migrator GRANT SELECT ON TABLES TO reader_api")
            check_boundaries(db)
        with pytest.raises(RuntimeError, match="unsafe_mailbox_privileges"), db.transaction():
            db.execute("GRANT UPDATE(status) ON chat_reader_backup.control TO reader_api")
            check_boundaries(db)
        check_boundaries(db)
        point = capture.capture(login("reader_backup"), store, assets)
        assert point["generation"] == (2 if legacy else 1)
        assert len(point["assets"]) == 1
        assert db.execute("SELECT count(*) FROM search_documents WHERE search_text LIKE '%Role drill%'").fetchone()[0]
        assert db.execute("SELECT count(*) FROM messages").fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM source_artifacts").fetchone()[0] == 0
    finally:
        api.dispose()
        worker.dispose()
        if db.execute("SELECT 1 FROM pg_replication_slots WHERE slot_name=%s AND database=current_database()",
                      (slot,)).fetchone():
            db.execute("SELECT pg_drop_replication_slot(%s)", (slot,))
        get_settings.cache_clear()
