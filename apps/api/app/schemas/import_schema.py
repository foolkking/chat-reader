from enum import StrEnum
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


ImportRecoveryMode = Literal["standard", "selective_append", "extension"]


class SourceProfile(StrEnum):
    chatgpt_exporter_json = "chatgpt_exporter_json"
    chatgpt_exporter_markdown = "chatgpt_exporter_markdown"
    chatgpt_exporter_combo = "chatgpt_exporter_combo"
    chat_reader_canjson_v1 = "chat_reader_canjson_v1"
    chat_reader_canjson_v2 = "chat_reader_canjson_v2"
    unknown = "unknown"


class SourceDetectionResult(BaseModel):
    source_profile: SourceProfile
    confidence: float = Field(ge=0, le=1)
    reason: str
    file_extension: str
    mime_guess: str | None
    size_bytes: int
    sha256: str
    warnings: list[str] = Field(default_factory=list)


class ImportPreviewFile(BaseModel):
    artifact_id: UUID
    filename: str
    source_profile: SourceProfile
    confidence: float
    sha256: str
    byte_size: int
    mime_guess: str | None
    file_extension: str
    warnings: list[str] = Field(default_factory=list)


class MessagePreview(BaseModel):
    role: str
    order_key: str
    plain_text_preview: str
    display_text_preview: str
    source_json_index: int | None
    source_markdown_index: int | None
    created_at: str | None = None
    source_node_id: str | None = None
    source_message_id: str | None = None
    source_parent_node_id: str | None = None
    source_child_node_ids: list[str] = Field(default_factory=list)
    is_primary_path: bool | None = None
    metadata_preview: dict = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    alignment_status: str = "json_only"


class ImportAlignmentIssue(BaseModel):
    source: str
    source_index: int
    role: str
    timestamp: str | None = None
    reason: str


class ConversationPreview(BaseModel):
    title: str
    source_type: str
    source_profile: str
    alignment_status: str
    message_count: int
    prompt_count: int
    response_count: int
    empty_message_count: int
    cleaned_thinking_summary_count: int
    first_user_message: str | None
    first_user_message_markdown: str | None = None
    node_count: int | None = None
    message_node_count: int | None = None
    primary_path_length: int | None = None
    branch_count: int = 0
    branch_node_count: int = 0
    has_branches: bool = False
    warnings: list[str] = Field(default_factory=list)
    messages: list[MessagePreview] = Field(default_factory=list)
    alignment_summary: dict[str, int] = Field(default_factory=dict)
    alignment_issues: list[ImportAlignmentIssue] = Field(default_factory=list)
    ignored_json_empty_count: int = 0
    ignored_markdown_empty_count: int = 0


class ImportPreviewResponse(BaseModel):
    import_id: UUID
    status: str
    files: list[ImportPreviewFile]
    warnings: list[str] = Field(default_factory=list)
    conversation_preview: ConversationPreview | None = None
    conversation_previews: list[ConversationPreview] = Field(default_factory=list)
    can_commit: bool = False
    commit_endpoint: str | None = None
    archive_summary: dict | None = None
    duplicate_conversation_id: UUID | None = None
    compatibility: str | None = None


class ImportCommitOptions(BaseModel):
    duplicate_policy: str = "clone"
    project_id: UUID | None = None
    create_archive_project: bool = False
    image_lane_width: int | None = Field(default=None, strict=True, ge=44, le=8192)


class SourceArtifactRead(BaseModel):
    artifact_id: UUID
    import_id: UUID
    filename: str
    safe_filename: str
    source_profile: SourceProfile
    source_type: str
    sha256: str
    byte_size: int
    mime_guess: str | None
    file_extension: str | None


class ImportWarningsResponse(BaseModel):
    import_id: UUID
    warnings: list[str]


class ImportStatusResponse(BaseModel):
    import_id: UUID
    recovery_mode: ImportRecoveryMode
    status: str
    phase: str
    progress: int = Field(ge=0, le=100)
    progress_units: dict[str, int | str] | None = None
    processed_messages: int
    total_messages: int
    conversation_ids: list[UUID] = Field(default_factory=list)
    conversation_count: int = 0
    message_count: int = 0
    filename: str | None = None
    error_message: str | None = None
    warnings: list[str] = Field(default_factory=list)
    queued_at: datetime | None = None
    started_at: datetime | None = None
    heartbeat_at: datetime | None = None
    completed_at: datetime | None = None
