from typing import Annotated
from pydantic import AfterValidator
from app.services.processing_quotas import quota_length
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator


AnnotationType = Literal["highlight", "underline", "strikethrough", "comment", "bookmark"]
AnnotationColor = Literal["yellow", "green", "blue", "pink"]
AnnotationAnchorStatus = Literal["valid", "remapped", "orphaned", "needs_review"]
AnnotationAnchorStatusInput = Literal["valid", "remapped", "orphaned", "needs_review", "active", "relocated", "stale"]

TEXT_ANNOTATION_TYPES = {"highlight", "underline", "strikethrough", "comment"}


class AnnotationContent(BaseModel):
    """Stored anchor invariants are independent of today's input quotas."""
    id: UUID | None = None
    message_id: UUID | None = None
    message_version_id: UUID | None = None
    annotation_type: AnnotationType = "highlight"
    color: AnnotationColor | None = "yellow"
    start_block_index: int | None = Field(default=None, ge=0)
    start_offset: int | None = Field(default=None, ge=0)
    end_block_index: int | None = Field(default=None, ge=0)
    end_offset: int | None = Field(default=None, ge=0)
    quote: str | None = None
    prefix: str | None = Field(default=None, max_length=500)
    suffix: str | None = Field(default=None, max_length=500)
    comment_markdown: str = ""
    anchor_status: AnnotationAnchorStatusInput = "valid"
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_anchor(self) -> "AnnotationContent":
        self.anchor_status = _normalize_anchor_status(self.anchor_status)
        if self.annotation_type in TEXT_ANNOTATION_TYPES:
            required = (self.message_id, self.message_version_id, self.start_block_index, self.end_block_index)
            if any(value is None for value in required) or not (self.quote or "").strip():
                raise ValueError("Text annotations require a message, version, block range, and quote.")
        elif self.message_id is None:
            raise ValueError("Bookmarks require a message.")
        return self


class AnnotationCreate(AnnotationContent):
    quote: Annotated[str | None, AfterValidator(quota_length("annotation_chars"))] = None
    comment_markdown: Annotated[str, AfterValidator(quota_length("annotation_chars"))] = ""


class AnnotationUpdate(BaseModel):
    base_revision: int = Field(ge=1)
    annotation_type: AnnotationType | None = None
    color: AnnotationColor | None = None
    comment_markdown: Annotated[str | None, AfterValidator(quota_length("annotation_chars"))] = Field(default=None)
    anchor_status: AnnotationAnchorStatusInput | None = None
    message_version_id: UUID | None = None
    start_block_index: int | None = Field(default=None, ge=0)
    start_offset: int | None = Field(default=None, ge=0)
    end_block_index: int | None = Field(default=None, ge=0)
    end_offset: int | None = Field(default=None, ge=0)
    quote: Annotated[str | None, AfterValidator(quota_length("annotation_chars"))] = Field(default=None)
    prefix: str | None = Field(default=None, max_length=500)
    suffix: str | None = Field(default=None, max_length=500)
    metadata: dict[str, Any] | None = None

    @field_validator("annotation_type")
    @classmethod
    def annotation_type_cannot_be_null(cls, value: AnnotationType | None) -> AnnotationType | None:
        if value is None:
            raise ValueError("annotation_type cannot be null when provided.")
        return value

    @field_validator("anchor_status")
    @classmethod
    def normalize_anchor_status(cls, value: AnnotationAnchorStatusInput | None) -> AnnotationAnchorStatusInput | None:
        return _normalize_anchor_status(value) if value is not None else None


class AnnotationRead(BaseModel):
    id: UUID
    conversation_id: UUID
    message_id: UUID | None
    message_version_id: UUID | None
    annotation_type: AnnotationType
    color: AnnotationColor | None
    start_block_index: int | None
    start_offset: int | None
    end_block_index: int | None
    end_offset: int | None
    quote: str | None
    prefix: str | None
    suffix: str | None
    comment_markdown: str
    anchor_status: AnnotationAnchorStatus
    revision: int
    is_deleted: bool
    conflict_of_id: UUID | None
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class AnnotationInboxItem(AnnotationRead):
    conversation_title: str


class AnnotationInboxResponse(BaseModel):
    items: list[AnnotationInboxItem]
    limit: int
    offset: int
    total: int
    has_more: bool


class AnnotationInboxSummaryItem(BaseModel):
    id: UUID
    conversation_id: UUID
    conversation_title: str
    message_id: UUID | None
    message_version_id: UUID | None
    start_block_index: int | None
    annotation_type: AnnotationType
    anchor_status: AnnotationAnchorStatus
    revision: int
    quote_preview: str
    comment_preview: str
    quote_truncated: bool
    comment_truncated: bool
    created_at: datetime
    updated_at: datetime


class AnnotationInboxSummaryResponse(BaseModel):
    items: list[AnnotationInboxSummaryItem]
    total: int
    limit: int
    offset: int
    has_more: bool

class NotebookBlock(BaseModel):
    id: UUID
    type: Literal["markdown", "annotation_reference"]
    markdown: str | None = None
    annotation_id: UUID | None = None

    @model_validator(mode="after")
    def validate_content(self) -> "NotebookBlock":
        if self.type == "markdown" and self.markdown is None:
            raise ValueError("Markdown blocks require markdown content.")
        if self.type == "annotation_reference" and self.annotation_id is None:
            raise ValueError("Annotation reference blocks require annotation_id.")
        return self


class NotebookInputBlock(NotebookBlock):
    markdown: Annotated[str | None, AfterValidator(quota_length("notebook_block_chars"))] = None


class NotebookPut(BaseModel):
    id: UUID | None = None
    title: str | None = Field(default=None, max_length=200)
    blocks: Annotated[list[NotebookInputBlock], AfterValidator(quota_length("notebook_blocks"))] = Field(default_factory=list)
    base_revision: int = Field(default=0, ge=0)


class NotebookRead(BaseModel):
    id: UUID
    conversation_id: UUID
    title: str | None
    blocks: list[NotebookBlock]
    revision: int
    is_conflict: bool
    conflict_of_id: UUID | None
    created_at: datetime
    updated_at: datetime


class ConflictResolution(BaseModel):
    conflict_copy_id: UUID
    conflict_revision: int = Field(ge=1)
    choice: Literal["local", "server", "merge"]
    deleted: bool = False
    annotation: AnnotationCreate | None = None
    notebook: NotebookPut | None = None


class SyncOperation(BaseModel):
    operation_id: UUID
    entity_type: Literal["annotation", "notebook"]
    entity_id: UUID
    action: Literal["upsert", "delete", "resolve"]
    conversation_id: UUID
    base_revision: int = Field(default=0, ge=0)
    payload: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_resolution(self) -> "SyncOperation":
        if self.action == "resolve":
            resolution = ConflictResolution.model_validate(self.payload)
            if resolution.choice != "server":
                if self.entity_type == "annotation" and not resolution.deleted and resolution.annotation is None:
                    raise ValueError("Annotation resolution requires content.")
                if self.entity_type == "notebook" and (resolution.deleted or resolution.notebook is None):
                    raise ValueError("Notebook resolution requires content.")
        return self


class AnnotationSyncRequest(BaseModel):
    operations: Annotated[list[SyncOperation], AfterValidator(quota_length("batch_action_count"))] = Field(min_length=1)


class SyncOperationResult(BaseModel):
    operation_id: UUID
    entity_type: Literal["annotation", "notebook"]
    entity_id: UUID
    status: Literal["applied", "conflict", "duplicate"]
    revision: int
    conflict_copy_id: UUID | None = None


class AnnotationSyncResponse(BaseModel):
    results: list[SyncOperationResult]


def _normalize_anchor_status(value: str) -> AnnotationAnchorStatus:
    return {"active": "valid", "relocated": "remapped", "stale": "needs_review"}.get(value, value)  # type: ignore[return-value]
