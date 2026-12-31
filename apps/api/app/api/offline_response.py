"""Keep a download lease until the last response byte or disconnect."""
import logging
import uuid

import anyio
from fastapi import HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.orm import sessionmaker

from app.services.offline_download import release_offline_download, renew_offline_download

logger = logging.getLogger(__name__)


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
