from __future__ import annotations

import re
import tempfile
import uuid
import zipfile
from collections import Counter
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.models.attachment import AssetObject, Attachment
from app.models.conversation import Conversation
from app.models.export_artifact import ExportArtifact
from app.services.assets.asset_store import LocalAssetStore
from app.services.assets.attachment_service import (
    authorized_export_links,
    attachment_content,
    AttachmentAccessError,
)
from app.services.assets.object_integrity import AssetIntegrityError, stream_verified
from app.services.assets.scanner import scan_status_allows_use
from app.services.artifact_lifecycle import discard_owned_temporary, publish_zip_artifact, staging_path
from app.services.execution_control import business_progress
from app.services.exporting.archive_transaction import track_archive_object
from app.services.feature_policies import scoped_policy


class AttachmentDownloadError(ValueError):
    def __init__(self, message: str, status_code: int = 422):
        super().__init__(message)
        self.status_code = status_code


def validate_attachment_download(
    db: Session, *, conversation_id: uuid.UUID, attachment_ids: list[uuid.UUID]
) -> list[tuple[Attachment, AssetObject, Path]]:
    if not attachment_ids or len(set(attachment_ids)) != len(attachment_ids):
        raise AttachmentDownloadError("Select distinct attachments.")
    conversation = db.get(Conversation, conversation_id)
    if conversation is None or conversation.deleted_at is not None:
        raise AttachmentDownloadError("Conversation not found.", 404)
    limits = scoped_policy(db, conversation.owner_user_id)
    count = limits["attachment_batch_count"]
    if count and len(attachment_ids) > count:
        raise AttachmentDownloadError(f"Select at most {count} distinct attachments.")
    rows = []
    # Keep DB bind lists bounded even when no product quota is configured.
    for i in range(0, len(attachment_ids), 500):
        rows.extend(
            db.query(Attachment, AssetObject)
            .join(AssetObject, AssetObject.id == Attachment.asset_object_id)
            .filter(
                Attachment.id.in_(attachment_ids[i : i + 500]),
                Attachment.conversation_id == conversation_id,
                Attachment.status == "available",
                Attachment.deleted_at.is_(None),
                Attachment.resolution_status == "resolved",
                AssetObject.status == "available",
                AssetObject.deleted_at.is_(None),
            )
            .all()
        )
    if len(rows) != len(attachment_ids):
        raise AttachmentDownloadError(
            "One or more attachments are unavailable or outside this conversation."
        )
    by_id = {attachment.id: (attachment, asset) for attachment, asset in rows}
    total = sum(by_id[item][1].byte_size for item in attachment_ids)
    size = limits["attachment_batch_mb"]
    if size and total > size * 1024 * 1024:
        raise AttachmentDownloadError(
            f"Selected attachments exceed the configured {size} MiB limit."
        )
    result = []
    for attachment_id in attachment_ids:
        attachment, asset = by_id[attachment_id]
        if asset.storage_deleted_at is not None or not scan_status_allows_use(attachment.scan_status):
            raise AttachmentDownloadError("Attachment content is not available.", 423)
        try:
            path = attachment_content(attachment).path
        except AttachmentAccessError as exc:
            raise AttachmentDownloadError(str(exc), exc.status_code) from exc
        result.append((attachment, asset, path))
    return result


def create_attachment_download(
    db: Session,
    *,
    conversation_id: uuid.UUID,
    attachment_ids: list[uuid.UUID],
    job_id: uuid.UUID,
    progress_callback=None,
) -> ExportArtifact:
    rows = validate_attachment_download(
        db, conversation_id=conversation_id, attachment_ids=attachment_ids
    )
    conversation = db.get(Conversation, conversation_id)
    export_root = Path(get_settings().export_storage_dir).resolve()
    export_dir = (export_root / str(job_id)).resolve()
    if not export_dir.is_relative_to(export_root):
        raise AttachmentDownloadError("Invalid export path.")
    export_dir.mkdir(parents=True, exist_ok=True)
    destination = (
        export_dir
        / f"{_safe_name(conversation.display_title if conversation else 'attachments')}-attachments.zip"
    )
    temporary = staging_path(destination)
    names = _entry_names(rows)
    artifact_id = uuid.uuid4()
    owner = conversation.owner_user_id
    identities = [(asset.id, asset.sha256, asset.byte_size) for _, asset, _ in rows]
    counts = Counter(identities)
    # Only duplicate business attachments need replay. Never reopen an untrusted
    # source after verifying it, or retain its bytes in the worker heap.
    offsets = {}
    try:
        replay = tempfile.TemporaryFile(dir=export_dir) if len(counts) < len(rows) else nullcontext()
        with replay as copies, zipfile.ZipFile(
            temporary,
            "w",
            compression=zipfile.ZIP_DEFLATED,
            allowZip64=True,
            compresslevel=6,
        ) as archive:
            for index, ((source, _, _), entry_name, identity) in enumerate(
                zip(rows, names, identities, strict=True), start=1
            ):
                # Recheck after admission and at each read. A blocked object
                # must never leak through a ZIP even when policy changed.
                attachment = db.scalar(
                    select(Attachment)
                    .options(joinedload(Attachment.asset_object))
                    .where(Attachment.id == source.id)
                    .execution_options(populate_existing=True)
                )
                if attachment is None or attachment.asset_object is None:
                    raise AttachmentDownloadError("Attachment changed during export.", 409)
                asset = attachment.asset_object
                if (attachment.conversation_id != conversation_id or attachment.asset_object_id != asset.id
                        or (asset.id, asset.sha256, asset.byte_size) != identity
                        or attachment.status != "available" or not scan_status_allows_use(attachment.scan_status)
                        or asset.storage_deleted_at is not None):
                    raise AttachmentDownloadError("Attachment changed during export.", 409)
                path = attachment_content(attachment).path
                _write_entry(archive, entry_name, path, asset, copies if counts[identity] > 1 else None, offsets)
                if progress_callback:
                    progress_callback(
                        "assets", min(98, int(index * 98 / len(rows))), index, len(rows)
                    )
        # A policy/deletion change during compression also prevents publishing.
        db.expire_all()
        current = validate_attachment_download(
            db, conversation_id=conversation_id, attachment_ids=attachment_ids
        )
        if (conversation.owner_user_id != owner
                or [(asset.id, asset.sha256, asset.byte_size) for _, asset, _ in current] != identities):
            raise AttachmentDownloadError("Attachment changed during export.", 409)
        published = publish_zip_artifact(
            temporary,
            destination,
            category="export",
            artifact_id=artifact_id,
            required_entries=(names[0],),
        )
        track_archive_object(db, LocalAssetStore(export_root, initialize=False), destination.relative_to(export_root).as_posix())
        links = ((key, conversation_id, obj[0]) for key, obj in zip(attachment_ids, identities, strict=True))
        if not authorized_export_links(db, links):
            raise AttachmentDownloadError("Attachment changed during export.", 409)
    except AssetIntegrityError as exc:
        raise AttachmentDownloadError("Attachment failed integrity verification. Upload the original file again.", 409) from exc
    except AttachmentAccessError as exc:
        raise AttachmentDownloadError(str(exc), exc.status_code) from exc
    except OSError as exc:
        raise AttachmentDownloadError("Attachment export could not be completed. Check storage and retry.", 503) from exc
    finally:
        discard_owned_temporary(temporary, category="attachment_download")
    artifact = ExportArtifact(
        id=artifact_id,
        job_id=job_id,
        conversation_id=conversation_id,
        scope_type="conversation",
        format="attachment-batch-zip",
        filename=destination.name,
        storage_uri=str(destination),
        sha256=published.sha256,
        byte_size=published.byte_size,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
    )
    db.add(artifact)
    db.flush()
    return artifact


def _write_entry(archive, name, path, asset, copies, offsets):
    entry = zipfile.ZipInfo.from_file(path, name)
    entry.compress_type = archive.compression
    if asset.id not in offsets:
        with path.open("rb") as source, archive.open(entry, "w") as output:
            if copies is None:
                stream_verified(source, asset, output)
                return
            offset = copies.seek(0, 2)
            stream_verified(source, asset, output, copies)
        offsets[asset.id] = offset, entry.CRC
        return

    offset, crc = offsets[asset.id]
    copies.seek(offset)
    remaining = asset.byte_size
    with archive.open(entry, "w") as output:
        while remaining:
            chunk = copies.read(min(256 * 1024, remaining))
            if not chunk:
                raise AssetIntegrityError("Incomplete attachment replay.")
            output.write(chunk)
            remaining -= len(chunk)
            business_progress(byte_count=len(chunk))
    if entry.CRC != crc or entry.file_size != asset.byte_size:
        raise AssetIntegrityError("Attachment replay changed.")


def _entry_names(rows: list[tuple[Attachment, AssetObject, Path]]) -> list[str]:
    used: set[str] = set()
    next_suffix: dict[tuple[str, str], int] = {}
    output: list[str] = []
    for attachment, asset, _path in rows:
        name = _safe_name(attachment.display_name)
        candidate = name
        if candidate.casefold() in used:
            path = Path(name)
            prefix, suffix = f"{path.stem}--{asset.sha256[:6]}", path.suffix
            candidate = f"{prefix}{suffix}"
            key = (prefix.casefold(), suffix.casefold())
            # Entries are only added. Earlier suffixes stay occupied, including
            # those taken by real filenames before a duplicate appeared.
            counter = next_suffix.get(key, 2)
            while candidate.casefold() in used:
                candidate = f"{prefix}-{counter}{suffix}"
                counter += 1
            next_suffix[key] = counter
        used.add(candidate.casefold())
        output.append(candidate)
    return output


def _safe_name(value: str) -> str:
    name = (
        Path(value.replace("\\", "/"))
        .name.strip()
        .replace("\r", "_")
        .replace("\n", "_")
    )
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return name[:220] or "attachment.bin"
