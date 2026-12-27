"""Restore a synthetic system archive into an empty, migrated test database."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path


def peak_bytes() -> int | None:
    if sys.platform == "win32":
        return None
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)


def verify_restored_fixture(db, fixture, root_id):
    """Read committed rows and object bytes from the target, independently of restore counts."""
    from sqlalchemy import func, select
    from app.models.attachment import AssetObject, Attachment, MessageVersionAttachment
    from app.models.conversation import Conversation
    from app.models.message import Message
    from app.models.message_version import MessageVersion
    from app.services.assets.asset_store import get_asset_store
    from app.services.assets.object_integrity import stored_bytes_match

    conversation = db.scalars(select(Conversation)).one()
    expected = fixture["attachment_hashes"]
    size = fixture["attachment_bytes_each"]
    count = fixture["message_count"]
    if (conversation.owner_user_id, conversation.message_count, conversation.turn_count) != (
        root_id, count, fixture["turn_count"],
    ):
        raise RuntimeError("Restored conversation ownership or counters differ from the fixture.")
    for model, amount in (
        (Message, count), (MessageVersion, count), (Attachment, fixture["attachment_count"]),
        (MessageVersionAttachment, fixture["expected_attachment_reference_count"]),
        (AssetObject, fixture["unique_asset_content_count"]),
    ):
        if db.scalar(select(func.count()).select_from(model)) != amount:
            raise RuntimeError(f"Unexpected restored row count for {model.__tablename__}.")

    statement = (
        select(Message.role, MessageVersion.display_text, MessageVersion.blocks, Attachment.id, AssetObject.sha256)
        .select_from(Message)
        .join(MessageVersion, (Message.current_version_id == MessageVersion.id)
              & (MessageVersion.message_id == Message.id))
        .outerjoin(MessageVersionAttachment, MessageVersionAttachment.message_version_id == MessageVersion.id)
        .outerjoin(Attachment, (Attachment.id == MessageVersionAttachment.attachment_id)
                   & (Attachment.conversation_id == Message.conversation_id))
        .outerjoin(AssetObject, AssetObject.id == Attachment.asset_object_id)
        .where(Message.conversation_id == conversation.id, Message.is_deleted.is_(False))
        .order_by(Message.order_key).execution_options(yield_per=256)
    )
    seen = 0
    for index, (role, text, blocks, attachment, digest) in enumerate(db.execute(statement)):
        turn = index // 2
        user = index % 2 == 0
        body = f"Synthetic prompt {turn}." if user else f"Synthetic response {turn}."
        has_attachment = user and turn < len(expected)
        if has_attachment:
            body += f"\n\n[Attachment {turn}](cr-asset://{attachment})"
        # display_text preserves source Markdown. plain_text is a derived
        # search projection that only contains the caption after rebuilding.
        block_ids = [b["data"]["attachmentId"] for b in blocks if b["block_type"] == "attachment"]
        if (role != ("user" if user else "assistant") or text != body
                or block_ids != ([str(attachment)] if has_attachment else [])
                or has_attachment != (attachment is not None)
                or digest != (expected[turn] if has_attachment else None)):
            raise RuntimeError(f"Restored message or attachment mismatch at index {index}.")
        seen += 1
    if seen != count:
        raise RuntimeError("Restored current-version sequence is incomplete.")
    store = get_asset_store()
    remaining = set(expected)
    for asset in db.scalars(select(AssetObject).execution_options(yield_per=128)):
        if asset.byte_size != size or asset.sha256 not in remaining or not stored_bytes_match(store, asset):
            raise RuntimeError("Restored asset bytes do not match the fixture.")
        remaining.remove(asset.sha256)
    if remaining:
        raise RuntimeError("Restored assets are incomplete.")
    return {"messages": seen, "references": len(expected), "objects": len(set(expected))}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if os.environ.get("APP_ENV") != "test" or not os.environ.get("DATABASE_URL"):
        parser.error("Set APP_ENV=test and DATABASE_URL for a disposable restore database.")
    report = json.loads(args.archive.with_suffix(".json").read_text(encoding="utf-8"))
    fixture, metadata = report["fixture"], report["system_archive"]
    with args.archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if (fixture["profile"] != "attachment_metadata" or metadata["sha256"] != digest
            or metadata["byte_size"] != args.archive.stat().st_size):
        raise RuntimeError("The downloaded archive does not match its benchmark report.")
    before = peak_bytes()
    from sqlalchemy import select
    from app.core.database import SessionLocal
    from app.models.conversation import Conversation
    from app.models.user import User
    from app.services.auth import ROOT_ADMIN_USER_ID
    from app.services.exporting.system_archive import SYSTEM_ARCHIVE_VERSION, restore_system_archive
    from app.services.processing_quotas import processing_policy

    if metadata["version"] != SYSTEM_ARCHIVE_VERSION:
        raise RuntimeError("Benchmark archive format is out of date.")
    with SessionLocal() as db:
        # Alembic seeds this identity. Never infer an owner from an email or
        # bypass the normal source-to-target account mapping checks.
        if (db.execute(select(User.id, User.role)).all() != [(ROOT_ADMIN_USER_ID, "ADMIN")]
                or db.scalar(select(Conversation.id).limit(1)) is not None):
            raise RuntimeError("Expected a fresh migration with only the seeded root administrator.")
        started = time.perf_counter()
        # This standalone client has neither the HTTP policy dependency nor
        # the job wrapper. Resolve the destination's policy before preflight.
        with processing_policy(db, ROOT_ADMIN_USER_ID):
            restored = restore_system_archive(db, args.archive, target_root_id=ROOT_ADMIN_USER_ID)
            db.commit()
    duration = time.perf_counter() - started
    after = peak_bytes()
    with SessionLocal() as db:
        verified = verify_restored_fixture(db, fixture, ROOT_ADMIN_USER_ID)
    result = {
        "version": SYSTEM_ARCHIVE_VERSION,
        "archive_bytes": args.archive.stat().st_size,
        "archive_sha256": digest,
        "elapsed_ms": round(duration * 1000, 2),
        "verification_ms": round((time.perf_counter() - started - duration) * 1000, 2),
        "process_peak_rss_bytes": after,
        "process_rss_delta_bytes": max(0, after - before) if after is not None and before is not None else None,
        "restored_counts": restored,
        "verified": verified,
        "database_url_present": True,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
