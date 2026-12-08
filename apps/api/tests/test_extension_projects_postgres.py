"""Real migration and row-lock authority checks on a disposable PostgreSQL database."""
import os
import uuid
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from test_import_profile_postgres import isolated_schema  # noqa: F401

pytestmark = pytest.mark.skipif(os.environ.get("SETTINGS_POSTGRES_INTEGRATION") != "1", reason="explicit disposable PostgreSQL required")


def test_project_permission_upgrade_defaults_denied_and_roundtrips(isolated_schema):
    engine, migrate = isolated_schema
    migrate("20261207_0070")
    user, device = uuid.uuid4(), uuid.uuid4()
    with engine.begin() as db:
        db.execute(text("INSERT INTO users (id,role,status,credential_version,created_at,updated_at) VALUES (:id,'USER','ACTIVE',1,now(),now())"), {"id": user})
        db.execute(text("INSERT INTO extension_devices (id,user_id,client,credential_version,access_until,expires_at,created_at) VALUES (:id,:user,:client,1,now()+interval '1 day',now()+interval '1 day',now())"), {"id": device, "user": user, "client": "a"*32})
    migrate("head")
    with engine.begin() as db:
        assert db.scalar(text("SELECT project_management FROM extension_devices WHERE id=:id"), {"id": device}) is False
        db.execute(text("UPDATE extension_devices SET project_management=true WHERE id=:id"), {"id": device})
    migrate("20261207_0070", "downgrade")
    migrate("head")
    with engine.connect() as db:
        assert db.scalar(text("SELECT project_management FROM extension_devices WHERE id=:id"), {"id": device}) is False
        assert db.scalar(text("SELECT count(*) FROM users WHERE id=:id"), {"id": user}) == 1


def test_committed_permission_revocation_blocks_a_pre_authenticated_mutation(isolated_schema, monkeypatch):
    from fastapi import HTTPException
    from types import SimpleNamespace
    from app.models.user import User
    from app.models.auth import AuthPrincipal
    from app.models.reader_extension import ExtensionDevice
    from app.api.routes.extension_projects import device as check
    from app.core.config import get_settings
    engine, migrate = isolated_schema; migrate("head")
    monkeypatch.setenv("AUTH_ENABLED", "true");monkeypatch.setenv("AUTH_SESSION_SECRET", "synthetic-projects-secret-at-least-32-chars")
    monkeypatch.setenv("READER_EXTENSION_IDS", "a"*32);get_settings.cache_clear()
    now=datetime.now(timezone.utc)
    with Session(engine) as db:
        u=User(id=uuid.uuid4(), normalized_email="project-lock@example.test");db.add(u);db.flush()
        p=AuthPrincipal(id="project-lock",user_id=u.id,credential_version=1,password_hash="synthetic");db.add(p)
        g=ExtensionDevice(id=uuid.uuid4(),user_id=u.id,client="a"*32,credential_version=1,project_management=True,
            access_until=now+timedelta(minutes=10),expires_at=now+timedelta(days=1),created_at=now)
        db.add(g);db.commit();auth=SimpleNamespace(session_id=g.id,user_id=u.id)
    waiting=Event()
    def late_request():
        with Session(engine) as db:
            waiting.set()
            with pytest.raises(HTTPException) as caught:check(db,auth,mutate=True)
            assert caught.value.status_code==403
    with Session(engine) as db, ThreadPoolExecutor(max_workers=1) as pool:
        # Lock order is the same as permission consent and credential revocation.
        db.scalar(select(User).where(User.id==auth.user_id).with_for_update())
        g=db.get(ExtensionDevice,auth.session_id,with_for_update=True);g.project_management=False
        late=pool.submit(late_request);assert waiting.wait(5);db.commit();late.result(timeout=10)
