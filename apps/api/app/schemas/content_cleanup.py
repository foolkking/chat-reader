from typing import Annotated
from pydantic import AfterValidator
from app.services.processing_quotas import quota_length
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class CleanupRuleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    match_value: str = Field(min_length=1, max_length=500)
    case_sensitive: bool = True
    role_filter: Literal["user", "assistant", "system", "tool"] | None = None
    matcher_mode: Literal["EXACT", "NORMALIZED", "APPROXIMATE"] = "EXACT"
    boundary_mode: Literal["ANYWHERE", "WHOLE_LINE", "BLOCK_END"] = "ANYWHERE"


class CleanupRuleUpdate(BaseModel):
    base_edit_token: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    base_revision: int | None = Field(default=None, ge=1)
    base_revision_id: UUID | None = None
    current_revision_id: UUID | None = None
    name: str | None = Field(default=None, min_length=1, max_length=200)
    status: Literal["ACTIVE", "DISABLED"] | None = None
    match_value: str | None = Field(default=None, min_length=1, max_length=500)
    case_sensitive: bool | None = None
    role_filter: Literal["user", "assistant", "system", "tool"] | None = None
    matcher_mode: Literal["EXACT", "NORMALIZED", "APPROXIMATE"] | None = None
    boundary_mode: Literal["ANYWHERE", "WHOLE_LINE", "BLOCK_END"] | None = None


class CleanupRuleTrial(CleanupRuleCreate):
    base_edit_token: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    rule_id: UUID | None = None
    base_revision: int | None = Field(default=None, ge=1)
    base_revision_id: UUID | None = None
    conversation_id: UUID | None = None


class CleanupRuleLearn(CleanupRuleTrial):
    confirmed: Literal[True]
    preview_token: str = Field(min_length=65, max_length=100)


class CleanupExceptionConfirm(BaseModel):
    confirmed: Literal[True]
    preview_token: str = Field(min_length=65, max_length=100)


class CleanupRuleRead(BaseModel):
    edit_token: str | None = None
    id: UUID
    name: str
    kind: str
    status: str
    scope: str
    detector_id: str | None
    revision: int
    revision_id: UUID | None = None
    held: bool = False
    revision_held: bool = False
    system_provided: bool = False
    published_revision_id: UUID | None = None
    match_value: str | None
    case_sensitive: bool
    role_filter: str | None
    matcher_mode: str
    normalization_profile: str
    boundary_mode: str
    last_used_at: datetime | None


class CleanupScanCreate(BaseModel):
    source: Literal["READER", "BATCH"] = "READER"
    scope_type: Literal["CURRENT_CONVERSATION", "SELECTED_CONVERSATIONS", "ALL_ACTIVE"]
    # ALL_ACTIVE may include a stale page from an older client. Admission
    # checks the actual account-owned snapshot, including global and rescans.
    conversation_ids: list[UUID] = Field(default_factory=list)
    message_id: UUID | None = None
    selection_start_offset: int | None = Field(default=None, ge=0)
    selection_end_offset: int | None = Field(default=None, ge=0)
    selection_text: str | None = Field(default=None, max_length=500)


class CleanupScanRead(BaseModel):
    id: UUID
    source: str
    status: str
    scope_type: str
    background_job_id: UUID | None
    background_job_status: str | None = None
    execution_state: Literal["running", "stopping"] | None = None
    business_progress_at: datetime | None = None
    stop_requested_at: datetime | None = None
    previous_scan_id: UUID | None = None
    progress: int
    processed_messages: int
    total_messages: int
    excluded_archived_count: int
    target_count: int
    project_target_count: int
    unassigned_target_count: int
    occurrence_count: int
    delete_count: int
    keep_count: int
    protected_count: int
    created_at: datetime
    completed_at: datetime | None
    error_message: str | None


class CleanupRemovalRange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start_offset: int = Field(ge=0, strict=True)
    end_offset: int = Field(gt=0, strict=True)


class CleanupRangeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_edit_token: str = Field(pattern=r"^[0-9a-f]{64}$")
    # Omission must not reset consent. Send explicit null to restore full bounds.
    ranges: list[CleanupRemovalRange] | None = Field(min_length=1, max_length=20)


class CleanupOccurrenceRead(BaseModel):
    id: UUID
    conversation_id: UUID
    conversation_title: str
    message_id: UUID
    message_version_id: UUID
    role: str
    rule_id: UUID
    rule_name: str
    detector_id: str | None
    kind: str
    reason_code: str
    decision: str
    start_offset: int
    end_offset: int
    line_start: int
    column_start: int
    match_text: str
    context_before: str
    context_after: str
    stale: bool
    match_mode: str
    evidence_codes: list[str] | None
    reviewed_ranges: list[CleanupRemovalRange] | None = None
    edit_token: str | None = None
    rule_revision_id: UUID | None = None
    rule_revision: int | None = None
    rule_settings: dict | None = None
    protection_confirmed: bool = False
    protection_types: list[str] = Field(default_factory=list)


class CleanupDecisionInput(BaseModel):
    occurrence_id: UUID
    decision: Literal["DELETE", "KEEP"]


class CleanupDecisionBatch(BaseModel):
    decisions: Annotated[list[CleanupDecisionInput], AfterValidator(quota_length("batch_action_count"))] = Field(min_length=1)
    protection_token: str | None = Field(default=None, min_length=65, max_length=100)


class CleanupFilteredDecision(BaseModel):
    decision: Literal["DELETE", "KEEP"]
    all_matching: Literal[True]
    rule_id: UUID | None = None
    conversation_id: UUID | None = None
    selected_only: bool = False
    protection_token: str | None = Field(default=None, min_length=65, max_length=100)


class CleanupProtectionPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    occurrence_ids: Annotated[list[UUID] | None, AfterValidator(quota_length("batch_action_count"))] = Field(default=None, min_length=1)
    rule_id: UUID | None = None
    conversation_id: UUID | None = None
    selected_only: bool = False
    limit: int = Field(default=20, ge=1, le=50)
    offset: int = Field(default=0, ge=0)


class CleanupApplyInput(BaseModel):
    preview_token: str | None = Field(default=None, min_length=64, max_length=64)


class CleanupApplyRead(BaseModel):
    applied: int
    conflicts: int
