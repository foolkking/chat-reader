"""Bounded verification of canonical attachment bytes, independent of authorization."""
from __future__ import annotations

import hashlib
import re
from contextlib import closing
from typing import BinaryIO

from sqlalchemy.orm import Session

from app.models.attachment import AssetObject
from app.services.assets.asset_store import AssetStore, LocalAssetStore, S3CompatibleAssetStore, StagedAsset
from app.services.execution_control import business_progress
from app.services.exporting.archive_transaction import release_staging_after_commit, track_archive_object


class AssetIntegrityError(ValueError):
    pass


def stream_verified(source: BinaryIO, asset: AssetObject, *outputs: BinaryIO) -> None:
    """Verify the actual write stream. Outputs must remain private until this returns."""
    from app.services.adaptive_import.memory_budget import streaming_budget

    bounded = streaming_budget()
    if bounded:
        from app.services.adaptive_import.bounded_io import CacheBoundedReader
        source = CacheBoundedReader(source)
    digest = hashlib.sha256()
    remaining = asset.byte_size
    while chunk := source.read(min(256 * 1024, remaining + 1)):
        remaining -= len(chunk)
        if remaining < 0:
            raise AssetIntegrityError("Attachment exceeds its recorded size.")
        digest.update(chunk)
        for output in outputs:
            if output.write(chunk) != len(chunk):
                raise OSError("Incomplete attachment write.")
        if not bounded:
            business_progress(byte_count=len(chunk))
    if remaining or digest.hexdigest() != asset.sha256:
        raise AssetIntegrityError("Attachment failed integrity verification.")


def stored_bytes_match(store: AssetStore, asset: AssetObject) -> bool:
    """Only definite absence or a byte mismatch authorizes replacement under the row lock."""
    if asset.storage_backend != store.backend:
        raise AssetIntegrityError("Attachment storage backend is unavailable.")
    cached = isinstance(store, S3CompatibleAssetStore) and store._cache_path(asset.storage_key).is_file()
    try:
        path = store.resolve_key(asset.storage_key)
        with path.open("rb") as source:
            stream_verified(source, asset)
        if cached:
            # A warm local materialization alone cannot prove that the remote object survived.
            response = store.client.get_object(Bucket=store.bucket, Key=asset.storage_key)
            with closing(response["Body"]) as source:
                stream_verified(source, asset)
    except AssetIntegrityError:
        return False
    except Exception as exc:
        from app.services.storage.disk_admission import is_storage_full
        if is_storage_full(exc):
            raise
        if isinstance(exc, FileNotFoundError) and not isinstance(store, S3CompatibleAssetStore):
            return False
        # The S3 adapter wraps all download errors as FileNotFoundError.
        if isinstance(store, S3CompatibleAssetStore):
            cause = exc.__cause__ if isinstance(exc, FileNotFoundError) else exc
            if getattr(cause, "response", {}).get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                return False
            raise OSError("Remote attachment could not be verified.") from exc
        raise
    return True


def repair_locked_object(db: Session, store: AssetStore, asset: AssetObject, staged: StagedAsset) -> None:
    """Caller has locked and admitted the existing row and scanned the incoming source."""
    if (staged.sha256, staged.byte_size) != (asset.sha256, asset.byte_size):
        raise AssetIntegrityError("Attachment replacement does not match.")
    old_key = asset.storage_key
    new_key = store.object_key()
    store.promote(staged.path, new_key)
    track_archive_object(db, store, new_key)
    # Recheck the promoted bytes before redirecting any historical or shared references.
    with store.resolve_key(new_key).open("rb") as source:
        stream_verified(source, asset)
    asset.storage_key = new_key
    asset.storage_deleted_at = None
    # Do not delete a legacy path, alias or cache entry of uncertain ownership.
    if (isinstance(store, LocalAssetStore) and re.fullmatch(r"objects/[0-9a-f]{2}/[0-9a-f]{32}", old_key)
            and store.root / old_key == store.resolve_key(old_key, must_exist=False)):
        release_staging_after_commit(db, store, old_key)
