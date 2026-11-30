"""Manage reader quotas and observe browser grants, without changing grant hashes.

Downgrade refuses nonrepresentable merge policies rather than silently narrowing them.
"""
import sqlalchemy as sa
from alembic import op

revision = "20261130_0067"
down_revision = "20261130_0066"
branch_labels = depends_on = None
# Frozen migration data (do not import live policy definitions).
FIELDS = (
    ("import_files", "maximum_import_files", 500),
    ("append_size_mb", "maximum_append_size_mb", -1),
    ("plugin_size_mb", "maximum_plugin_size_mb", -1),
    ("import_total_mb", "maximum_import_total_mb", 0),
    ("attachment_size_mb", "maximum_attachment_size_mb", 0),
    ("attachment_batch_count", "maximum_attachment_batch_count", 500),
    ("attachment_batch_mb", "maximum_attachment_batch_mb", 2048),
    ("export_batch_count", "maximum_export_batch_count", 5000),
    ("export_selected_count", "maximum_export_selected_count", 100000),
    ("extension_devices", "maximum_extension_devices", 32),
    ("extension_grant_days", "extension_grant_days", 30),
)


def _merge_checks(new):
    for table, name, expr in (
        (
            "instance_feature_policies",
            "ck_instance_feature_policies_import_size",
            "maximum_import_size_mb >= 0" if new else "maximum_import_size_mb > 0",
        ),
        (
            "user_limit_overrides",
            "ck_user_limit_import",
            f"import_size_mb IS NULL OR import_size_mb BETWEEN {0 if new else 1} AND 10240",
        ),
        (
            "instance_feature_policies",
            "ck_instance_feature_policies_merge_message_count",
            "maximum_merge_message_count >= 2"
            + (" OR maximum_merge_message_count = 0" if new else ""),
        ),
        (
            "user_limit_overrides",
            "ck_user_limit_merge",
            "merge_message_count IS NULL OR "
            + (
                "merge_message_count = 0 OR merge_message_count >= 2"
                if new
                else "merge_message_count BETWEEN 2 AND 100000"
            ),
        ),
    ):
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint(name, type_="check")
            batch.create_check_constraint(name, expr)


def upgrade():
    for account, instance, default in FIELDS:
        op.add_column(
            "instance_feature_policies",
            sa.Column(
                instance, sa.Integer(), server_default=str(default), nullable=False
            ),
        )
        op.add_column(
            "user_limit_overrides", sa.Column(account, sa.Integer(), nullable=True)
        )
    op.add_column(
        "extension_devices",
        sa.Column("last_refreshed_at", sa.DateTime(timezone=True), nullable=True),
    )
    # Old exceptions were increases only. Do not convert an ineffective legacy grant
    # into a new restriction when starting to honor deliberately lower overrides.
    for account, instance in (
        ("import_size_mb", "maximum_import_size_mb"),
        ("merge_message_count", "maximum_merge_message_count"),
    ):
        op.execute(
            sa.text(
                f"UPDATE user_limit_overrides SET {account}=NULL WHERE {account} < (SELECT {instance} FROM instance_feature_policies WHERE id=1)"
            )
        )
    _merge_checks(True)


def downgrade():
    bind = op.get_bind()
    active = bind.execute(
        sa.text(
            "SELECT count(*) FROM instance_feature_policies WHERE maximum_import_size_mb = 0 OR maximum_merge_message_count NOT BETWEEN 2 AND 100000"
        )
    ).scalar()
    overrides = bind.execute(
        sa.text(
            "SELECT count(*) FROM user_limit_overrides WHERE import_size_mb = 0 OR merge_message_count NOT BETWEEN 2 AND 100000"
        )
    ).scalar()
    if active or overrides:
        raise RuntimeError(
            "Choose file and merge limits representable by the previous version before downgrading."
        )
    _merge_checks(False)
    op.drop_column("extension_devices", "last_refreshed_at")
    for account, instance, _ in reversed(FIELDS):
        op.drop_column("user_limit_overrides", account)
        op.drop_column("instance_feature_policies", instance)
