"""Exercise 15,000 turns through the real append API and PostgreSQL worker.

Run explicitly with pytest from apps/api, against a disposable local Postgres
cluster. Metrics are written only to the new pytest task directory.
"""

import hashlib
import json
import os
import sys
import time
import uuid
from pathlib import Path
from sqlalchemy.engine import make_url

if (
    os.environ.get("APP_ENV") != "test"
    or os.environ.get("SETTINGS_POSTGRES_INTEGRATION") != "1"
    or make_url(os.environ["DATABASE_URL"]).host
    not in {"127.0.0.1", "::1", "localhost"}
):
    raise RuntimeError(
        "Use APP_ENV=test, SETTINGS_POSTGRES_INTEGRATION=1 and a local disposable PostgreSQL cluster."
    )
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "apps/api/tests"))
from test_append_ranges_postgres import (
    pg_client,
    isolated_schema,
    rows,
    stage,
    target,
    contents,
    endpoint,
    review,
    run,
    AppendItem,
    Attachment,
    ImportRecord,
    ConversationEvent,
    Conversation,
    choices,
)
from app.services.canonical import stream_persistence
from app.services.account_storage import usage
from app.services.feature_policies import get_feature_policy
from app.models.attachment import AssetObject, MessageVersionAttachment
from app.models.message import Message
from app.models.message_version import MessageVersion
from sqlalchemy import event
from app.core.config import get_settings


def test_fail_last_and_retry(pg_client, monkeypatch, tmp_path):
    client, factory = pg_client
    n = 30000
    count = 0
    stmt = 0
    start = time.perf_counter()

    def step(tag, **extra):
        with (tmp_path / "append-metrics.jsonl").open("a") as f:
            print(
                json.dumps(
                    dict(
                        tag=tag,
                        elapsed=round(time.perf_counter() - start, 4),
                        sql=stmt,
                        **extra,
                    )
                ),
                file=f,
            )

    @event.listens_for(factory.kw["bind"], "before_cursor_execute")
    def observe(*args):
        nonlocal stmt
        stmt += 1

    import app.services.search.search_indexer as indexer

    def instrument(module, attr):
        real_fn = getattr(module, attr)

        def timed(*args, **kwargs):
            step("start-" + attr)
            result = real_fn(*args, **kwargs)
            step("end-" + attr)
            return result

        monkeypatch.setattr(module, attr, timed)

    for attr in [
        "rebuild_headings_for_conversation",
        "rebuild_search_documents_for_conversation",
        "_sync_navigation_metadata",
        "sync_annotations_for_conversation",
    ]:
        instrument(indexer, attr)
    instrument(stream_persistence, "conversation_hash")

    def objects():
        files = []
        for path in Path(get_settings().asset_storage_dir).rglob("*"):
            if path.is_file():
                with path.open("rb") as handle:
                    files.append(
                        (
                            path.stat().st_size,
                            hashlib.file_digest(handle, "sha256").hexdigest(),
                        )
                    )
        return sorted(files)

    with factory() as db:
        p = get_feature_policy(db)
        p.storage_quota_enabled = True
        p.maximum_storage_bytes = 8 * 1024**3
        db.commit()
    cid = target(client)
    original = contents(cid)
    step("created")
    with factory() as db:
        uid = db.get(Conversation, uuid.UUID(cid)).owner_user_id
        before = usage(db, uid)
    raw = rows(n)
    iid, fields = stage(client, cid, raw)
    step("analysis")
    initial = objects()
    chosen = {**fields, "ranges": [[0, n]], "selected_count": n}
    assert (
        client.get(
            endpoint(iid, "choices"),
            params={"edition": fields["edition"], "volume": 0, "page": (n - 1) // 40},
        ).json()["items"][-1]["index"]
        == n - 1
    )

    def approve():
        consent = review(client, iid, chosen)
        assert (consent["add"], consent["skip"]) == (n, 0)
        step("review")
        approved = {**chosen, "receipt": consent["receipt"]}
        assert client.post(endpoint(iid, "confirm"), json=approved).status_code == 202
        step("confirmed")
        return approved

    approve()
    real = stream_persistence._persist_one

    def fail_final(*args, **kwargs):
        nonlocal count
        count += 1
        if count % 5000 == 0:
            step("rollback-progress", count=count)
        if count == n:
            raise ValueError("Synthetic late failure")
        return real(*args, **kwargs)

    with monkeypatch.context() as injection:
        injection.setattr(stream_persistence, "_persist_one", fail_final)
        run(iid)
    step("failed", writes=count)
    assert count == n and contents(cid) == original and objects() == initial
    with factory() as db:
        assert (
            db.query(AppendItem).count()
            == db.query(Attachment).count()
            == db.query(AssetObject).count()
            == 0
        )
        assert (
            db.query(ConversationEvent)
            .filter_by(event_type="messages_appended")
            .count()
            == 0
        )
        assert (
            db.get(Conversation, uuid.UUID(cid)).message_count == 2
            and db.query(Message).count() == db.query(MessageVersion).count() == 2
        )
        record = db.get(ImportRecord, uuid.UUID(iid))
        assert record.status == "failed" and not list(
            choices.directory(record).glob(".append-assets-*")
        )
        assert usage(db, uid) == before
    failed = client.get("/api/append-imports/" + iid).json()
    assert failed["submitted_selection"] == chosen and "Synthetic late" not in str(
        failed
    )
    step("rollback-verified")
    approved = approve()
    run(iid)
    step("retried")
    assert client.post(endpoint(iid, "confirm"), json=approved).status_code == 200
    actual = contents(cid)
    assert (
        len(actual) == n + 2
        and actual[:2] == original
        and all(
            a[3].split(" [report]")[0] == f"Synthetic ranged row {i}"
            for i, a in enumerate(actual[2:])
        )
    )
    assert len({a.order_key for a in actual}) == n + 2
    with factory() as db:
        assert (
            db.query(AppendItem).count() == n
            and db.query(Attachment).count() == db.query(AssetObject).count() == 1
        )
        assert (
            db.query(MessageVersionAttachment).count() == 2
            and db.query(MessageVersion).count() == n + 2
        )
        assert (
            db.get(Conversation, uuid.UUID(cid)).turn_count == 15001
            and db.get(Conversation, uuid.UUID(cid)).message_count == n + 2
        )
        assert (
            db.get(ImportRecord, uuid.UUID(iid)).status == "committed"
            and not (
                Path(get_settings().import_storage_dir) / str(uuid.UUID(iid))
            ).exists()
        )
        from app.models.search_document import SearchDocument
        from app.models.render_block import RenderBlock

        assert (
            db.query(SearchDocument).filter_by(document_type="message").count() == n + 2
        )
        assert db.query(RenderBlock).count() >= n + 2
        totals = usage(db, uid)
        assert (
            totals["attachments"] == len(b"example,2\n")
            and totals["messages"] > before["messages"]
        )
    step("complete", n=n, totals=totals)
