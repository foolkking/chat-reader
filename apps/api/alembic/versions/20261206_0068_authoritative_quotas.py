"""Make account quotas authoritative; expose previously hidden product limits."""
import sqlalchemy as sa
from alembic import op
revision = "20261206_0068"
down_revision = "20261130_0067"
branch_labels = depends_on = None
FIELDS = (
    ("append_legacy_indexes", "maximum_append_legacy_indexes", 250),
    ("append_ranges", "maximum_append_ranges", 4096),
    ("append_decision_kib", "maximum_append_decision_kib", 256),
    ("markdown_message_mb", "maximum_markdown_message_mb", 1),
    ('message_edit_chars', 'maximum_message_edit_chars', 200000),
    ('saved_search_count', 'maximum_saved_search_count', 20),
    ('export_preset_count', 'maximum_export_preset_count', 20),
    ('reading_list_count', 'maximum_reading_list_count', 500),
    ('offline_checklist_count', 'maximum_offline_checklist_count', 20),
    ('conversation_tag_count', 'maximum_conversation_tag_count', 100),
    ('frozen_share_messages', 'maximum_frozen_share_messages', 5000),
    ('frozen_share_headings', 'maximum_frozen_share_headings', 5000),
    ('frozen_share_blocks', 'maximum_frozen_share_blocks', 50000),
    ('frozen_share_mb', 'maximum_frozen_share_mb', 24),
    ('bundle_compressed_mb', 'maximum_bundle_compressed_mb', 512),
    ('bundle_expanded_mb', 'maximum_bundle_expanded_mb', 2048),
    ('bundle_object_mb', 'maximum_bundle_object_mb', 256),
    ('bundle_entries', 'maximum_bundle_entries', 5000),
    ('bundle_objects', 'maximum_bundle_objects', 2000),
    ('bundle_ratio', 'maximum_bundle_ratio', 100),
    ('bundle_depth', 'maximum_bundle_depth', 4),
    ('canonical_messages', 'maximum_canonical_messages', 100000),
    ('canonical_line_mb', 'maximum_canonical_line_mb', 32),
    ('canonical_depth', 'maximum_canonical_depth', 64),
    ('canonical_ratio', 'maximum_canonical_ratio', 200),
    ('skill_text_kib', 'maximum_skill_text_kib', 512),
    ('skill_upload_mb', 'maximum_skill_upload_mb', 16),
    ('skill_expanded_mb', 'maximum_skill_expanded_mb', 32),
    ('skill_member_mb', 'maximum_skill_member_mb', 8),
    ('skill_members', 'maximum_skill_members', 256),
    ('annotation_chars', 'maximum_annotation_chars', 20000),
    ('notebook_block_chars', 'maximum_notebook_block_chars', 50000),
    ('notebook_blocks', 'maximum_notebook_blocks', 5000),
    ('batch_action_count', 'maximum_batch_action_count', 10000),
    ('share_selected_count', 'maximum_share_selected_count', 10000),
    ("offline_compressed_mb", "maximum_offline_compressed_mb", 512),
    ("offline_expanded_mb", "maximum_offline_expanded_mb", 512),
    ("offline_entry_mb", "maximum_offline_entry_mb", 256),
    ("offline_checklist_targets", "maximum_offline_checklist_targets", 50),
    ("support_message_chars", "maximum_support_message_chars", 20000),
    ("attachment_queue_count", "maximum_attachment_queue_count", 100),
    ("archive_catalog_mb", "maximum_archive_catalog_mb", 8),
    ("archive_catalog_links", "maximum_archive_catalog_links", 32768),
    ("spool_record_mb", "maximum_spool_record_mb", 16),
    ("content_request_mb", "maximum_content_request_mb", 60),
    ('draft_line_mb', 'maximum_draft_line_mb', 1000),
)

# Freeze the upgrade mapping here; future application fields must not change a
# historical migration. Existing environment policies are materialized once.
ENVIRONMENT = {
    "bundle_compressed_mb": ("BUNDLE_MAX_COMPRESSED_BYTES", 1024**2),
    "bundle_expanded_mb": ("BUNDLE_MAX_EXPANDED_BYTES", 1024**2),
    "bundle_object_mb": ("BUNDLE_MAX_OBJECT_BYTES", 1024**2),
    "bundle_entries": ("BUNDLE_MAX_ENTRIES", 1),
    "bundle_objects": ("BUNDLE_MAX_OBJECTS", 1),
    "bundle_ratio": ("BUNDLE_MAX_COMPRESSION_RATIO", 1),
    "bundle_depth": ("BUNDLE_MAX_PATH_DEPTH", 1),
    "canonical_messages": ("CANJSON_MAX_MESSAGES", 1),
    "canonical_line_mb": ("CANJSON_MAX_LINE_BYTES", 1024**2),
    "canonical_depth": ("CANJSON_MAX_JSON_DEPTH", 1),
    "canonical_ratio": ("CANJSON_MAX_COMPRESSION_RATIO", 1),
}

def _legacy_default(name, default):
    import os
    setting, unit = ENVIRONMENT.get(name, ("", 1))
    raw = os.environ.get(setting)
    if raw is None:
        return default
    value = int(raw)
    # Round up to the displayed unit, never unexpectedly tighten an allowance.
    return max(1, (value + unit - 1) // unit)

def _file_bound(maximum):
    with op.batch_alter_table("user_limit_overrides") as batch:
        batch.drop_constraint("ck_user_limit_import", type_="check")
        batch.create_check_constraint("ck_user_limit_import", f"import_size_mb IS NULL OR import_size_mb BETWEEN 0 AND {maximum}")

def upgrade():
    _file_bound(2147483647)
    # Resolve the old environment-sensitive -1 once. Future -1 always means
    # inherit the displayed ordinary file policy, not a second hidden ceiling.
    import os
    legacy_file = int(os.environ.get("MAX_IMPORT_FILE_SIZE_MB", "500"))
    bind = op.get_bind()
    bind.execute(sa.text("UPDATE user_limit_overrides SET append_size_mb=import_size_mb WHERE append_size_mb IS NULL AND import_size_mb IS NOT NULL AND (SELECT maximum_append_size_mb FROM instance_feature_policies WHERE id=1)=-1"))
    bind.execute(sa.text("UPDATE instance_feature_policies SET maximum_append_size_mb=CASE WHEN maximum_import_size_mb < :legacy THEN maximum_import_size_mb ELSE 0 END WHERE maximum_append_size_mb=-1"), {"legacy": legacy_file})
    with op.batch_alter_table("instance_feature_policies") as batch:
        batch.alter_column("maximum_append_size_mb", existing_type=sa.Integer(), server_default="0")
    for account, instance, default in FIELDS:
        op.add_column("instance_feature_policies", sa.Column(instance, sa.Integer(), nullable=False, server_default=str(default)))
        op.add_column("user_limit_overrides", sa.Column(account, sa.Integer(), nullable=True))
        legacy = _legacy_default(account, default)
        if legacy != default:
            bind.execute(sa.text(f"UPDATE instance_feature_policies SET {instance}=:value"), {"value": legacy})

def downgrade():
    bind = op.get_bind()
    for account, maximum in (("import_size_mb", 10240), ("import_files", 1000), ("import_total_mb", 10240), ("attachment_size_mb", 10240)):
        for table, prefix in (("instance_feature_policies", "maximum_"), ("user_limit_overrides", "")):
            if bind.execute(sa.text(f"SELECT count(*) FROM {table} WHERE {prefix}{account} > :maximum"), {"maximum": maximum}).scalar():
                raise RuntimeError("Reduce quotas to legacy ranges before downgrading; no policy will be silently truncated.")
    for account, instance, default in FIELDS:
        if bind.execute(sa.text(f"SELECT count(*) FROM instance_feature_policies WHERE {instance} <> :value"), {"value": _legacy_default(account, default)}).scalar() or bind.execute(sa.text(f"SELECT count(*) FROM user_limit_overrides WHERE {account} IS NOT NULL")).scalar():
            raise RuntimeError("Restore legacy product quotas and clear their account overrides before downgrading.")
    _file_bound(10240)
    with op.batch_alter_table("instance_feature_policies") as batch:
        batch.alter_column("maximum_append_size_mb", existing_type=sa.Integer(), server_default="-1")
    for account, instance, _ in reversed(FIELDS):
        op.drop_column("user_limit_overrides", account)
        op.drop_column("instance_feature_policies", instance)
