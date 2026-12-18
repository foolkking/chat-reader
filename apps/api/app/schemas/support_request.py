from typing import Annotated, Literal
from pydantic import AfterValidator
from app.services.processing_quotas import quota_length
from pydantic import BaseModel, ConfigDict, Field, model_validator


class RequestedLimits(BaseModel):
    model_config = ConfigDict(extra="forbid")
    import_size_mb: int | None = Field(default=None, ge=1, le=2147483647, strict=True)
    merge_message_count: int | None = Field(default=None, ge=2, le=2147483647, strict=True)


class RequestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    kind: Literal["LIMIT", "QUESTION", "ISSUE"]
    title: str = Field(min_length=1, max_length=160)
    body: Annotated[str, AfterValidator(quota_length("support_message_chars"))] = Field(min_length=1)
    limits: RequestedLimits = Field(default_factory=RequestedLimits)
    notify_admin: bool = False
    notify_replies: bool = False

    @model_validator(mode="after")
    def validate_limits(self):
        has_limits = bool(self.limits.model_dump(exclude_none=True))
        if (self.kind == "LIMIT") != has_limits:
            raise ValueError("Limit requests need at least one requested limit; other requests cannot change limits.")
        return self


class RequestReply(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    base_revision: int = Field(ge=1)
    body: Annotated[str, AfterValidator(quota_length("support_message_chars"))] = Field(min_length=1)
    notify: bool = False


class RequestDecision(RequestReply):
    action: Literal["APPROVE", "REJECT", "RESOLVE", "REQUEST_INFO", "WITHDRAW"]
    limits: RequestedLimits = Field(default_factory=RequestedLimits)


class AdministrativeLimits(RequestedLimits):
    storage_bytes: int | None = Field(default=None, ge=0, le=2**53 - 1, strict=True)
    import_size_mb: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    merge_message_count: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    message_edit_chars: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    saved_search_count: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    export_preset_count: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    reading_list_count: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    offline_checklist_count: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    conversation_tag_count: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    frozen_share_messages: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    frozen_share_headings: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    frozen_share_blocks: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    frozen_share_mb: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    bundle_compressed_mb: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    bundle_expanded_mb: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    bundle_object_mb: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    bundle_entries: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    bundle_objects: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    bundle_ratio: int | None = Field(default=None, ge=1, le=2147483647, strict=True)
    bundle_depth: int | None = Field(default=None, ge=1, le=2147483647, strict=True)
    canonical_messages: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    canonical_line_mb: int | None = Field(default=None, ge=1, le=2147483647, strict=True)
    canonical_depth: int | None = Field(default=None, ge=1, le=2147483647, strict=True)
    canonical_ratio: int | None = Field(default=None, ge=1, le=2147483647, strict=True)
    skill_text_kib: int | None = Field(default=None, ge=1, le=2147483647, strict=True)
    skill_upload_mb: int | None = Field(default=None, ge=1, le=2147483647, strict=True)
    skill_expanded_mb: int | None = Field(default=None, ge=1, le=2147483647, strict=True)
    skill_member_mb: int | None = Field(default=None, ge=1, le=2147483647, strict=True)
    skill_members: int | None = Field(default=None, ge=1, le=2147483647, strict=True)
    annotation_chars: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    notebook_block_chars: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    notebook_blocks: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    batch_action_count: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    share_selected_count: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    context_part_mb: int | None = Field(default=None, ge=1, le=2147483647, strict=True)
    background_tasks: int | None = Field(default=None, ge=0, le=2, strict=True)
    append_legacy_indexes: int | None = Field(default=None, ge=1, le=2147483647, strict=True)
    append_ranges: int | None = Field(default=None, ge=1, le=2147483647, strict=True)
    append_decision_kib: int | None = Field(default=None, ge=1, le=2147483647, strict=True)
    markdown_message_mb: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    offline_compressed_mb: int | None = Field(default=None, ge=1, le=2147483647, strict=True)
    offline_expanded_mb: int | None = Field(default=None, ge=1, le=2147483647, strict=True)
    offline_entry_mb: int | None = Field(default=None, ge=1, le=2147483647, strict=True)
    offline_checklist_targets: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    support_message_chars: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    attachment_queue_count: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    archive_catalog_mb: int | None = Field(default=None, ge=1, le=2147483647, strict=True)
    archive_catalog_links: int | None = Field(default=None, ge=1, le=2147483647, strict=True)
    spool_record_mb: int | None = Field(default=None, ge=1, le=2147483647, strict=True)
    content_request_mb: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    draft_line_mb: int | None = Field(default=None, ge=1, le=2147483647, strict=True)
    import_files: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    append_size_mb: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    plugin_size_mb: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    import_total_mb: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    attachment_size_mb: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    attachment_batch_count: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    attachment_batch_mb: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    export_batch_count: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    export_selected_count: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    extension_devices: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    extension_grant_days: int | None = Field(default=None, ge=1, le=3650, strict=True)

    @model_validator(mode="after")
    def validate_merge(self):
        if self.merge_message_count == 1:
            raise ValueError("Merge limit must be zero or at least two.")
        return self


class LimitOverrideUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    base_revision: int = Field(ge=0)
    limits: AdministrativeLimits
    reason: str = Field(min_length=1, max_length=2000)
