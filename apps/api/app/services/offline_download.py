"""Lease-bound responses for offline package downloads."""
from __future__ import annotations

import logging
import stat
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import anyio
from fastapi import HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import delete, exists, select
from sqlalchemy.orm import sessionmaker

from app.core.observability import structured_event
from app.models.background_job import BackgroundJob
from app.models.export_artifact import ExportArtifact
from app.services.worker_maintenance import bound_worker_transaction
from app.models.offline_package_artifact import OfflinePackageArtifact
from app.models.offline_package_lease import OfflinePackageLease

logger = logging.getLogger(__name__)
DOWNLOAD_SECONDS = 90
OFFLINE_PACKAGE_TTL_SECONDS = 3 * 60


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    """Normalize timezone-aware and SQLite-naive timestamps to UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def offline_package_expired(package: OfflinePackageArtifact, *, now: datetime | None = None) -> bool:
    timestamp = now or _now()
    return _as_utc(package.created_at) + timedelta(seconds=OFFLINE_PACKAGE_TTL_SECONDS) <= timestamp


def acquire_offline_download(db, storage_uri: str, *, now: datetime | None = None) -> uuid.UUID:
    lease_id = uuid.uuid4()
    timestamp = now or _now()
    db.add(
        OfflinePackageLease(
            storage_uri=storage_uri,
            lease_id=lease_id,
            expires_at=timestamp + timedelta(seconds=DOWNLOAD_SECONDS),
        )
    )
    db.flush()
    return lease_id


def renew_offline_download(factory, storage_uri: str, lease_id: uuid.UUID) -> bool:
    with factory() as db:
        lease = db.scalar(
            select(OfflinePackageLease).where(
                OfflinePackageLease.storage_uri == storage_uri,
                OfflinePackageLease.lease_id == lease_id,
            ).with_for_update()
        )
        if lease is None or _as_utc(lease.expires_at) <= _now():
            return False
        lease.expires_at = _now() + timedelta(seconds=DOWNLOAD_SECONDS)
        db.commit()
        return True


def release_offline_download(factory, storage_uri: str, lease_id: uuid.UUID) -> None:
    with factory() as db:
        db.execute(
            delete(OfflinePackageLease).where(
                OfflinePackageLease.storage_uri == storage_uri,
                OfflinePackageLease.lease_id == lease_id,
            )
        )
        db.commit()


def has_active_offline_lease(db, storage_uri: str, *, now: datetime | None = None) -> bool:
    timestamp = now or _now()
    return db.scalar(
        select(OfflinePackageLease.lease_id)
        .where(
            OfflinePackageLease.storage_uri == storage_uri,
            OfflinePackageLease.expires_at > timestamp,
        )
        .limit(1)
    ) is not None


def cleanup_offline_artifacts(paths, *, root: Path, session_factory, unlinker=None) -> int:
    """Delete superseded files unless a browser transfer still owns them."""
    root = root.resolve()
    failures = 0
    deletable: list[Path] = []
    for candidate in paths:
        path = Path(candidate)
        if path.parent != root or path.is_symlink() or path.resolve() != path:
            failures += 1
            structured_event(logger, logging.WARNING, "artifact_cleanup_failed", category="offline", reason="outside_root")
            continue
        with session_factory() as db:
            if has_active_offline_lease(db, str(path)):
                structured_event(logger, logging.INFO, "artifact_cleanup_deferred", category="offline", reason="active_download")
                continue
        deletable.append(path)
    if unlinker is not None and deletable:
        return failures + int(unlinker(deletable, root=root, category="offline"))
    for path in deletable:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            failures += 1
            structured_event(logger, logging.WARNING, "artifact_cleanup_failed", category="offline", reason="unlink_failed")
    return failures


def _validate_package_file(db, root: Path, package: OfflinePackageArtifact) -> int:
    path = Path(package.storage_uri)
    if (
        package.scope_type not in {"all", "project", "conversation"}
        or path.parent != root
        or path.name != f"offline-{package.scope_type}-{package.job_id}.crpkg"
        or path.name != package.filename
        or path.is_symlink()
        or path.resolve() != path
        or db.scalar(select(OfflinePackageArtifact.id).where(
            OfflinePackageArtifact.storage_uri == package.storage_uri,
            OfflinePackageArtifact.id != package.id,
        ).limit(1)) is not None
        or db.scalar(select(ExportArtifact.id).where(ExportArtifact.storage_uri == package.storage_uri).limit(1)) is not None
    ):
        raise ValueError("unsafe_offline_artifact")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return 0  # A previous unlink succeeded but its DB transaction did not.
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != package.byte_size:
        raise ValueError("unsafe_offline_artifact")
    return info.st_size


def reclaim_expired_offline_packages(
    session_factory,
    root: Path,
    *,
    now: datetime | None = None,
    limit: int = 20,
    should_continue=None,
    superseded_ids: list[uuid.UUID] | None = None,
    unlinker=None,
) -> dict[str, int]:
    """Expire on delivery time, not queue time. Keep the DB reference until unlink succeeds."""
    timestamp = _as_utc(now or _now())
    cutoff = timestamp - timedelta(seconds=OFFLINE_PACKAGE_TTL_SECONDS)
    root = Path(root).resolve()
    permitted = should_continue or (lambda: True)
    counts = {"reclaimed": 0, "bytes": 0, "failed": 0, "deferred": 0}
    if not permitted() or limit <= 0:
        return counts
    limit = min(limit, 100)
    if superseded_ids is not None:
        package_ids = superseded_ids[:limit]
    else:
        active_lease = exists(select(OfflinePackageLease.lease_id).where(
            OfflinePackageLease.storage_uri == OfflinePackageArtifact.storage_uri,
            OfflinePackageLease.expires_at > timestamp,
        ))
        with session_factory() as db:
            bound_worker_transaction(db)
            # Rotate over the due rows so permanent I/O errors cannot block later packages.
            due = select(OfflinePackageArtifact.id).join(BackgroundJob, BackgroundJob.id == OfflinePackageArtifact.job_id).where(
                OfflinePackageArtifact.created_at <= cutoff,
                BackgroundJob.job_type == "offline_package",
                BackgroundJob.status == "committed",
                ~active_lease,
            )
            pivot = uuid.uuid4()
            order = OfflinePackageArtifact.id
            package_ids = list(db.scalars(due.where(order >= pivot).order_by(order).limit(limit)))
            if len(package_ids) < limit and permitted():
                package_ids.extend(db.scalars(due.where(order < pivot).order_by(order).limit(limit - len(package_ids))))

    for package_id in package_ids:
        if not permitted():
            break
        with session_factory() as db:
            bound_worker_transaction(db)
            package = db.scalar(select(OfflinePackageArtifact).where(
                OfflinePackageArtifact.id == package_id,
            ).with_for_update(skip_locked=True))
            if package is None:
                counts["deferred"] += 1
                continue
            job = db.get(BackgroundJob, package.job_id)
            if (
                job is None or job.job_type != "offline_package" or job.status != "committed"
                or not (offline_package_expired(package, now=timestamp) or (job.result or {}).get("offline_superseded"))
            ):
                counts["deferred"] += 1
                continue
            # New downloads must hold the package lock; deleting only stale leases
            # also serializes with in-flight renewals before the final recheck.
            db.execute(delete(OfflinePackageLease).where(
                OfflinePackageLease.storage_uri == package.storage_uri,
                OfflinePackageLease.expires_at <= timestamp,
            ))
            if has_active_offline_lease(db, package.storage_uri, now=timestamp) or not permitted():
                counts["deferred"] += 1
                continue
            try:
                byte_size = _validate_package_file(db, root, package)
                path = Path(package.storage_uri)
                if not permitted():
                    counts["deferred"] += 1
                    break
                if unlinker is None:
                    path.unlink(missing_ok=True)
                elif unlinker([path], root=root, category="offline"):
                    raise OSError("unlink_failed")
                db.delete(package)
                db.commit()
                counts["reclaimed"] += 1
                counts["bytes"] += byte_size
            except (OSError, ValueError) as exc:
                db.rollback()
                counts["failed"] += 1
                structured_event(
                    logger, logging.WARNING, "artifact_cleanup_failed", category="offline",
                    reason="unsafe_path" if isinstance(exc, ValueError) else "unlink_failed",
                )
    if counts["reclaimed"] or counts["failed"]:
        structured_event(logger, logging.INFO, "offline_package_reclamation", **counts)
    return counts


class OfflineFileResponse(FileResponse):
    def __init__(self, *args, session_factory: sessionmaker, storage_uri: str, lease_id: uuid.UUID, **kwargs):
        super().__init__(*args, **kwargs)
        self.session_factory = session_factory
        self.storage_uri = storage_uri
        self.lease_id = lease_id

    async def __call__(self, scope, receive, send):
        async def keep_alive():
            while True:
                await anyio.sleep(15)
                if not await anyio.to_thread.run_sync(
                    renew_offline_download,
                    self.session_factory,
                    self.storage_uri,
                    self.lease_id,
                ):
                    raise RuntimeError("Offline download lease expired")

        # Do not hand the path to an ASGI pathsend extension. The lease must
        # cover the actual response lifetime, not merely route construction.
        scope = {
            **scope,
            "extensions": {
                key: value
                for key, value in scope.get("extensions", {}).items()
                if key != "http.response.pathsend"
            },
        }
        try:
            if not await anyio.to_thread.run_sync(
                renew_offline_download,
                self.session_factory,
                self.storage_uri,
                self.lease_id,
            ):
                raise HTTPException(410, "Offline download has expired. Generate it again.")
            async with anyio.create_task_group() as group:
                group.start_soon(keep_alive)
                await super().__call__(scope, receive, send)
                group.cancel_scope.cancel()
        finally:
            with anyio.CancelScope(shield=True):
                try:
                    await anyio.to_thread.run_sync(
                        release_offline_download,
                        self.session_factory,
                        self.storage_uri,
                        self.lease_id,
                    )
                except Exception as exc:
                    structured_event(
                        logger,
                        logging.WARNING,
                        "offline_download_release_failed",
                        error_class=type(exc).__name__,
                    )
