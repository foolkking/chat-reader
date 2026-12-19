"""Allow every nonnegative merge-message maximum.

The merge-message field is a maximum business quota, not a minimum operation
size. Zero continues to mean unlimited; one is a valid maximum that can be
used to disable multi-message merges without inventing a separate switch.
"""
from alembic import op


revision = "20261219_0074"
down_revision = "20261218_0073"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint(
        "ck_instance_feature_policies_merge_message_count",
        "instance_feature_policies",
        type_="check",
    )
    op.create_check_constraint(
        "ck_instance_feature_policies_merge_message_count",
        "instance_feature_policies",
        "maximum_merge_message_count >= 0",
    )
    op.drop_constraint("ck_user_limit_merge", "user_limit_overrides", type_="check")
    op.create_check_constraint(
        "ck_user_limit_merge",
        "user_limit_overrides",
        "merge_message_count IS NULL OR merge_message_count >= 0",
    )


def downgrade():
    from sqlalchemy import text

    connection = op.get_bind()
    has_single_message_limit = connection.execute(
        text(
            "SELECT EXISTS (SELECT 1 FROM instance_feature_policies "
            "WHERE maximum_merge_message_count = 1) OR "
            "EXISTS (SELECT 1 FROM user_limit_overrides WHERE merge_message_count = 1)"
        )
    ).scalar()
    if has_single_message_limit:
        raise RuntimeError(
            "Cannot downgrade while a merge-message quota of 1 exists."
        )
    op.drop_constraint(
        "ck_user_limit_merge", "user_limit_overrides", type_="check"
    )
    op.create_check_constraint(
        "ck_user_limit_merge",
        "user_limit_overrides",
        "merge_message_count IS NULL OR merge_message_count = 0 "
        "OR merge_message_count >= 2",
    )
    op.drop_constraint(
        "ck_instance_feature_policies_merge_message_count",
        "instance_feature_policies",
        type_="check",
    )
    op.create_check_constraint(
        "ck_instance_feature_policies_merge_message_count",
        "instance_feature_policies",
        "maximum_merge_message_count = 0 OR maximum_merge_message_count >= 2",
    )
