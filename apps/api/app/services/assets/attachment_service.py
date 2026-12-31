import uuid
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from tempfile import SpooledTemporaryFile

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.attachment import AssetObject, Attachment, MessageVersionAttachment
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.share import Share
from app.schemas.attachment import AssetObjectRead, AttachmentRead
from app.services.assets.asset_store import get_asset_store
from app.services.assets.scanner import allowed_scan_statuses, scan_status_allows_use
from app.services.exporting.selection_scope import uuid_members
from app.services.ownership import LEGACY_OWNERSHIP_SCOPE, OwnershipScope


class AttachmentAccessError(ValueError):
    def __init__(self, message: str, status_code: int = 404) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class AttachmentContent:
    attachment: Attachment
    asset_object: AssetObject
    path: Path


def get_owner_attachment(
    db: Session,
    attachment_id: uuid.UUID,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> Attachment:
    attachment = (
        db.query(Attachment)
        .join(Conversation, Conversation.id == Attachment.conversation_id)
        .filter(
            Attachment.id == attachment_id,
            Attachment.deleted_at.is_(None),
            Conversation.deleted_at.is_(None),
            ownership_scope.predicate(Conversation),
        )
        .first()
    )
    if attachment is None:
        raise AttachmentAccessError("Attachment not found.")
    return attachment


def get_share_attachment(db: Session, share: Share, attachment_id: uuid.UUID) -> Attachment:
    # Frozen shares are text-only. A newer version of a message cannot grant
    # that snapshot access to a file added after publication.
    if share.content_mode != "live":
        raise AttachmentAccessError("Attachment not found.")
    query = (
        db.query(Attachment)
        .join(MessageVersionAttachment, MessageVersionAttachment.attachment_id == Attachment.id)
        .join(MessageVersion, MessageVersion.id == MessageVersionAttachment.message_version_id)
        .join(Message, Message.id == MessageVersion.message_id)
        .filter(
            Message.current_version_id == MessageVersion.id,
            Attachment.id == attachment_id,
            Attachment.conversation_id == share.conversation_id,
            Attachment.deleted_at.is_(None),
            Attachment.status != "detached",
            Message.conversation_id == share.conversation_id,
            Message.is_deleted.is_(False),
            Message.deleted_at.is_(None),
        )
    )
    if share.scope == "selected_messages":
        query = query.filter(uuid_members(db, Message.id, [uuid.UUID(str(item)) for item in share.selected_message_ids]))
    attachment = query.first()
    if attachment is None:
        raise AttachmentAccessError("Attachment not found.")
    return attachment


def usable_asset_predicate():
    """SQL counterpart of the object checks for streamed exports and size estimates."""
    return (
        (AssetObject.status == "available") & AssetObject.deleted_at.is_(None)
        & AssetObject.storage_deleted_at.is_(None) & AssetObject.scan_status.in_(allowed_scan_statuses())
    )


def usable_reference_predicate(*, allow_detached: bool = False):
    # Apply this *after* selecting the appropriate ownership/history scope.
    # Migration archives also preserve tombstones that have historical links.
    statuses = ("available", "detached") if allow_detached else ("available",)
    return (
        Attachment.status.in_(statuses) & (Attachment.resolution_status == "resolved")
        & Attachment.scan_status.in_(allowed_scan_statuses())
    )


def archive_reference_predicate():
    # A historical tombstone can be exported only for a surviving version
    # in this conversation. A link in another conversation cannot authorize it.
    history = (
        select(MessageVersionAttachment.id)
        .join(MessageVersion, MessageVersion.id == MessageVersionAttachment.message_version_id)
        .join(Message, Message.id == MessageVersion.message_id)
        .where(MessageVersionAttachment.attachment_id == Attachment.id,
               Message.conversation_id == Attachment.conversation_id).correlate(Attachment).exists()
    )
    active = Attachment.deleted_at.is_(None) & (Attachment.status == "available")
    return usable_reference_predicate(allow_detached=True) & (active | history)


def authorized_export_links(db, links, *, historical=False, allow_detached=False, lock=True):
    """Recheck just the links embedded by the writer, without refreshing ORM bodies.

    A plain bundle can preserve the old snapshot on legitimate replacement.
    In that case its caller checks the original object separately.
    """
    predicate = archive_reference_predicate() if historical else (
        usable_reference_predicate(allow_detached=allow_detached) & Attachment.deleted_at.is_(None)
    )
    remaining = iter(links)
    while batch := list(islice(remaining, 200)):
        expected = {key: (conversation, asset) for key, conversation, asset in batch}
        query = (
            select(Attachment.id, Attachment.conversation_id, Attachment.asset_object_id)
            .join(AssetObject, AssetObject.id == Attachment.asset_object_id)
            .where(Attachment.id.in_(expected), predicate, usable_asset_predicate())
            .order_by(Attachment.id)
        )
        if lock:
            query = query.with_for_update(read=True, of=(Attachment, AssetObject))
        for key, conversation, asset in db.execute(query):
            cid, original = expected.pop(key)
            if cid != conversation or (original is not None and original != asset):
                return False
        if expected:
            return False
    return True


class ArchiveLinks:
    """Retain only three UUIDs per embedded reference, never body or file bytes."""

    def __init__(self, directory):
        self.stream = SpooledTemporaryFile(max_size=64 * 1024, dir=directory)

    def add(self, attachment):
        self.stream.write(attachment.id.bytes + attachment.conversation_id.bytes + attachment.asset_object_id.bytes)

    def __iter__(self):
        self.stream.seek(0)
        while row := self.stream.read(48):
            yield uuid.UUID(bytes=row[:16]), uuid.UUID(bytes=row[16:32]), uuid.UUID(bytes=row[32:])

    def close(self):
        self.stream.close()


def attachment_available(attachment: Attachment, *, allow_detached: bool = False) -> bool:
    """Check both the conversation's reference and the shared object after authorization."""
    asset = attachment.asset_object
    return (
        attachment.deleted_at is None
        and (attachment.status == "available" or (allow_detached and attachment.status == "detached"))
        and attachment.resolution_status == "resolved"
        and scan_status_allows_use(attachment.scan_status)
        and asset is not None and asset.status == "available"
        and asset.deleted_at is None and asset.storage_deleted_at is None
        and scan_status_allows_use(asset.scan_status)
    )


def attachment_content(attachment: Attachment) -> AttachmentContent:
    # Detaching removes the file from the conversation's current file list,
    # not from retained message versions. Historical owner reads remain valid;
    # batch admission and public links still require an active attachment.
    if attachment.deleted_at is not None or attachment.status not in {"available", "detached"}:
        raise AttachmentAccessError("Attachment content is not available.", 423)
    asset = attachment.asset_object
    if attachment.resolution_status != "resolved" or asset is None:
        raise AttachmentAccessError("Attachment content is unresolved.", 409)
    if not attachment_available(attachment, allow_detached=True):
        raise AttachmentAccessError("Attachment content is not available.", 423)
    try:
        path = get_asset_store().resolve_key(asset.storage_key)
    except (ValueError, FileNotFoundError) as exc:
        raise AttachmentAccessError("Attachment content is missing.") from exc
    return AttachmentContent(attachment=attachment, asset_object=asset, path=path)


def attachment_read(attachment: Attachment, *, content_prefix: str = "/api/attachments") -> AttachmentRead:
    asset = attachment.asset_object
    shared = content_prefix.startswith("/api/shared/")
    metadata = attachment.metadata_ or {}
    if shared:
        # Both embedded Reader blocks and single-file responses use this
        # projection. Never forward arbitrary import metadata or upload IDs.
        from app.services.assets.image_geometry import DISPLAY_KEY, KEY, selected_display, selected_geometry
        metadata = {}
        if geometry := selected_geometry(attachment):
            metadata[KEY] = geometry
        if display := selected_display(attachment):
            metadata[DISPLAY_KEY] = display
    content_available = attachment_available(attachment, allow_detached=not shared)
    asset_read = AssetObjectRead(
        id=asset.id,
        sha256=asset.sha256,
        byte_size=asset.byte_size,
        detected_mime_type=asset.detected_mime_type,
        detected_extension=asset.detected_extension,
        scan_status=asset.scan_status,
        status=asset.status,
    ) if asset is not None else None
    base = f"{content_prefix}/{attachment.id}/content"
    return AttachmentRead(
        id=attachment.id,
        conversation_id=attachment.conversation_id,
        asset_object=asset_read,
        original_filename=attachment.display_name if shared else attachment.original_filename,
        display_name=attachment.display_name,
        declared_mime_type=attachment.declared_mime_type,
        detected_mime_type=attachment.detected_mime_type or (asset.detected_mime_type if asset else None),
        status=attachment.status,
        scan_status=attachment.scan_status,
        source_type=attachment.source_type,
        source_attachment_id=None if shared else attachment.source_attachment_id,
        metadata=metadata,
        resolution_status=attachment.resolution_status,
        created_at=attachment.created_at,
        content_url=f"{base}?disposition=inline" if content_available else None,
        download_url=f"{base}?disposition=attachment" if content_available else None,
    )


def attachment_read_with_geometry(attachment: Attachment, *, content_prefix: str = "/api/attachments") -> AttachmentRead:
    """Authorized single-detail reads only; no database mutation or derivative."""
    from app.services.assets.image_geometry import KEY, inspect_geometry, selected_geometry
    result = attachment_read(attachment, content_prefix=content_prefix)
    if result.content_url and selected_geometry(attachment) is None:
        value = inspect_geometry(attachment.asset_object)
        metadata = {key: item for key, item in result.metadata.items() if key != KEY}
        if value:
            metadata[KEY] = value
        return result.model_copy(update={"metadata": metadata})
    return result
