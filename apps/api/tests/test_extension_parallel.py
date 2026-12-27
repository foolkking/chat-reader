"""Two real checksummed transfers, public receipts and canonical PG writes; no sleeps in the business path."""
import hashlib
import io
import json
import os
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import Response, UploadFile
from sqlalchemy import text

from app.api.routes import reader_extension as api
from app.core.config import get_settings
from app.models.reader_extension import ExtensionDevice
from app.services import (
    extension_parallel as policy,
    extension_transfer as transfer,
    worker_supervisor as supervisor,
)
from app.services.ownership import OwnershipScope
from app.workers.shutdown import WorkerShutdown
from test_extension_release_postgres import grants, CLIENT  # noqa: F401
from test_import_profile_postgres import isolated_schema  # noqa: F401
from test_reader_extension import package


def test_headroom_and_same_target_fail_closed(monkeypatch):
    monkeypatch.setattr(
        policy, "effective_total_memory_bytes", lambda: 640 * policy.MIB
    )
    for free, expected in [
        (None, False),
        (policy.MIN_AVAILABLE - 1, False),
        (policy.MIN_AVAILABLE, True),
    ]:
        monkeypatch.setattr(policy, "available_memory_bytes", lambda: free)
        assert policy.has_headroom() is expected
    row = ("i", "u", "a", "t", frozenset({"asset"}))
    assert not policy.independent(row, ("j", "u", "b", "t", frozenset()))
    assert not policy.independent(row, ("j", "u", "a", None, frozenset()))
    assert not policy.independent(row, ("j", "u", "b", None, row[4]))
    assert policy.independent(row, ("j", "u", "b", None, frozenset()))


@pytest.mark.skipif(
    os.environ.get("SETTINGS_POSTGRES_INTEGRATION") != "1",
    reason="explicit disposable PostgreSQL required",
)
@pytest.mark.parametrize("mode", ["dual", "pressure", "same_attachment", "five_selected"])
def test_same_device_commits_and_canonical_write_intervals(grants, monkeypatch, tmp_path, mode):
    factory, _, context, _ = grants
    if mode == "pressure":
        monkeypatch.setattr(policy, "available_memory_bytes", lambda: policy.MIN_AVAILABLE - 1)
    engine = factory.kw["bind"]
    monkeypatch.setenv("DATABASE_URL", engine.url.render_as_string(hide_password=False))
    monkeypatch.setenv("IMPORT_STORAGE_DIR", str(tmp_path / "imports"))
    monkeypatch.setenv("READER_EXTENSION_CAPTURE", "true")
    get_settings.cache_clear()
    monkeypatch.setattr(supervisor, "SessionLocal", factory)
    monkeypatch.setattr(supervisor, "engine", engine)
    # The supervisor normally binds its monitor factory at import. Point just the test
    # monitors at this test's disposable DB; spawned business executors inherit DATABASE_URL.
    original = supervisor.supervise
    monkeypatch.setattr(
        supervisor, "supervise", lambda *a, **kw: original(*a, factory=factory, **kw)
    )
    scope = OwnershipScope(context.user_id)
    now = datetime.now(timezone.utc)
    with factory() as db:
        grant = ExtensionDevice(
            user_id=context.user_id,
            client=CLIENT,
            credential_version=1,
            created_at=now,
            access_until=now + timedelta(hours=1),
            expires_at=now + timedelta(days=1),
        )
        db.add(grant)
        db.commit()
        device = grant.id
        from app.services.projects.project_service import ensure_default_project

        ensure_default_project(
            db, scope
        )  # existing account destination, as in a batch import
        db.execute(text("CREATE TABLE measured_writes(cid uuid, at timestamptz)"))
        db.execute(
            text(
                "CREATE FUNCTION measure_write() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN INSERT INTO measured_writes VALUES(NEW.conversation_id,clock_timestamp()); RETURN NEW; END $$"
            )
        )
        db.execute(
            text(
                "CREATE TRIGGER measure AFTER INSERT ON messages FOR EACH ROW EXECUTE FUNCTION measure_write()"
            )
        )
        db.commit()
    request = SimpleNamespace(
        state=SimpleNamespace(
            auth=SimpleNamespace(user_id=context.user_id, session_id=device)
        )
    )
    ids = []
    keys = []
    count = 5 if mode == "five_selected" else 2
    # The old 120-row write window could be shorter than the skew between
    # two cold interpreters. Exercise the same longer queue in all three
    # scheduling modes, then require a full 120 writes from *each* writer
    # within the common interval. No sleeps or barriers in either worker.
    window_rows = 120
    n = window_rows if mode == "five_selected" else 8 * window_rows
    picker_keys = os.environ.get("READER_SYNTHETIC_FIVE_KEYS") if count == 5 else None
    inputs = [uuid.UUID(value) for value in json.loads(picker_keys)] if picker_keys else [uuid.uuid4() for _ in range(count)]
    assert len(set(inputs)) == len(inputs) == count
    for index, key in enumerate(inputs):
        output = io.BytesIO()
        original_pkg = package(
            [
                (
                    "user" if i % 2 == 0 else "assistant",
                    f"Synthetic row {i}: "
                    + ("Text. " * 30)
                    + ("[report](assets/report.csv)" if i == n - 1 else "End"),
                )
                for i in range(n)
            ],
            file=f"value,{0 if mode == 'same_attachment' else index}\n".encode(),
        )
        with zipfile.ZipFile(io.BytesIO(original_pkg)) as src, zipfile.ZipFile(
            output, "w"
        ) as dst:
            for name in src.namelist():
                raw = src.read(name)
                if name == "manifest.json":
                    raw = json.dumps(
                        {**json.loads(raw), "source_id": f"synthetic-parallel-{index}"}
                    ).encode()
                dst.writestr(name, raw)
        data = output.getvalue()
        assert len(data) <= policy.MAX_FILE
        digest = hashlib.sha256(data).hexdigest()
        keys.append(key)
        with factory() as db:
            assert api.upload_receipt(key, request, db) == {"id": None}
            transfer.begin(db, scope, device, key, len(data), digest, None, False)
            transfer.chunk(
                db,
                scope,
                device,
                key,
                0,
                digest,
                UploadFile(io.BytesIO(data), size=len(data)),
            )
            ids.append(transfer.finish(db, scope, device, key)["id"])
            db.commit()
    reporter = SimpleNamespace(superseded=False)

    def drive(stage):
        with factory() as db:
            identity = supervisor.claim(db)
            assert identity and db.info["bounded_plugin"], stage
        child = supervisor.spawn(*identity)
        supervisor.supervise_pair(child, identity[2], reporter, WorkerShutdown())
        assert child.returncode == 0

    def finish_stage(stage):
        # Two-task tests retain the strong bound on the actual number of claims.
        if count == 2:
            drive(stage)
            if mode != "dual":
                drive(stage)
            return
        for _ in range(count):
            drive(stage)
            with factory() as db:
                states = [api.import_state(iid, request, db) for iid in ids]
            if all(r["review"] if stage == "analysis" else r["status"] == "committed" for r in states):
                return
        pytest.fail(f"Not all selected tasks reached {stage}")

    finish_stage("analysis")
    for key, iid in zip(keys, ids):
        with factory() as db:
            assert api.upload_receipt(key, request, db)["id"] == iid
            info = api.import_state(iid, request, db)
            assert info["review"], (info["status"], info["phase"], info.get("failure"))
            api.confirm(
                iid,
                api.Decision(receipt=info["review"]["receipt"]),
                request,
                Response(),
                db,
            )
    finish_stage("commit")
    with factory() as db:
        receipts = [api.import_state(i, request, db) for i in ids]
        assert len(set(ids)) == count
        assert [api.upload_receipt(k, request, db)["id"] for k in keys] == ids
        assert [r["status"] for r in receipts] == ["committed"] * count, [
            (r["status"], r["phase"], r.get("failure")) for r in receipts
        ]
        assert len({r["conversation_id"] for r in receipts}) == count and all(
            r["conversation_id"] and r["result"]["completeness"] == "complete"
            for r in receipts
        )
        ranks = db.execute(
            text("SELECT manual_sort_order,unclassified_sort_order FROM conversations")
        ).all()
        expected_ranks = [1024 * i for i in range(1, count + 1)]
        assert sorted(a for a, _ in ranks) == sorted(b for _, b in ranks) == expected_ranks
        spans = db.execute(
            text("SELECT min(at),max(at),count(*) FROM measured_writes GROUP BY cid")
        ).all()
        assert len(spans) == count and all(s[2] == n for s in spans)
        if count == 5:
            print(f"Selected five; distinct request keys {len(set(keys))}; accepted {len(set(ids))}; "
                  f"committed {len(receipts)}; canonical messages {sum(s[2] for s in spans)}; "
                  f"keys from picker replay: {bool(picker_keys)}", flush=True)
            return
        overlap = (min(s[1] for s in spans) - max(s[0] for s in spans)).total_seconds()
        print(
            "Synthetic committed receipts:",
            [r["status"] for r in receipts],
            "; UTC first/last canonical INSERTs:",
            [
                (
                    a.astimezone(timezone.utc).isoformat(),
                    b.astimezone(timezone.utc).isoformat(),
                    count,
                )
                for a, b, count in spans
            ],
            "; overlap seconds:",
            overlap,
            flush=True,
        )
        assert (overlap > 0) == (mode == "dual"), (mode, overlap)
        if mode == "dual":
            simultaneous = db.execute(
                text(
                    "SELECT count(*) FROM measured_writes "
                    "WHERE at BETWEEN :start AND :end GROUP BY cid"
                ),
                {"start": max(s[0] for s in spans), "end": min(s[1] for s in spans)},
            ).scalars().all()
            print("Canonical inserts in common interval:", simultaneous, flush=True)
            assert len(simultaneous) == count and min(simultaneous) >= window_rows
