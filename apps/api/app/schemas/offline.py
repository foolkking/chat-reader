from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


class OfflineCatalogConversation(BaseModel):
    id: UUID
    display_title: str
    project_id: UUID | None
    project_name: str | None
    revision: int
    estimated_bytes: int
    updated_at: datetime | None


class OfflineCatalogProject(BaseModel):
    id: UUID
    name: str
    conversation_ids: list[UUID]
    revision: str
    estimated_bytes: int


class OfflineCatalogResponse(BaseModel):
    revision: str
    generated_at: datetime
    estimated_bytes: int
    conversations: list[OfflineCatalogConversation]
    projects: list[OfflineCatalogProject]


class OfflineChangeBase(BaseModel):
    """The device's actual local copy. Neither identity nor hashes grant access."""

    version: Literal[1]
    account_id: UUID
    conversation_id: UUID
    revision: int = Field(ge=1)
    generation: str = Field(pattern=r"^[a-f0-9]{64}$")
    rows: str
    assets: str


class OfflinePackageCreate(BaseModel):
    scope: Literal["conversation"]
    conversation_id: UUID | None = None
    project_id: UUID | None = None
    known_revisions: dict[UUID, int] = Field(default_factory=dict)
    include_assets: Literal["none", "small", "all"] = "all"
    change_base: OfflineChangeBase | None = None

    @model_validator(mode="after")
    def validate_scope_id(self) -> "OfflinePackageCreate":
        if self.scope == "conversation" and self.conversation_id is None:
            raise ValueError("conversation_id is required for conversation scope.")
        if any(revision < 0 for revision in self.known_revisions.values()):
            raise ValueError("known_revisions values must be non-negative.")
        if self.change_base is not None and (
            self.change_base.conversation_id != self.conversation_id
            or self.known_revisions.get(self.conversation_id, self.change_base.revision) != self.change_base.revision
        ):
            raise ValueError("Offline update base does not match the selected conversation.")
        return self


class OfflinePackageQueued(BaseModel):
    package_id: UUID
    job_id: UUID
    status: str
    scope: Literal["conversation"]
    estimated_bytes: int = Field(ge=0)
    catalog_revision: str


class OfflinePackageRead(BaseModel):
    id: UUID
    job_id: UUID
    scope: str
    scope_id: UUID | None
    catalog_revision: str
    filename: str
    sha256: str
    byte_size: int
    conversation_count: int
    created_at: datetime
