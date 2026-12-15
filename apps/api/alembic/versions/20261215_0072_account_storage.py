"""Optional account storage policy; preserve every legacy value on upgrade."""
from alembic import op
import sqlalchemy as sa

revision = "20261215_0072"
down_revision = "20261208_0071"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("instance_feature_policies") as table:
        table.add_column(sa.Column("storage_quota_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
        table.add_column(sa.Column("maximum_storage_bytes", sa.BigInteger(), nullable=False, server_default="0"))
        table.create_check_constraint("ck_instance_storage_bytes", "maximum_storage_bytes BETWEEN 0 AND 9007199254740991")
    with op.batch_alter_table("user_limit_overrides") as table:
        table.add_column(sa.Column("storage_bytes", sa.BigInteger()))
        table.create_check_constraint("ck_user_storage_bytes", "storage_bytes IS NULL OR storage_bytes BETWEEN 0 AND 9007199254740991")


def downgrade():
    conn = op.get_bind()
    if (conn.scalar(sa.text("SELECT count(*) FROM instance_feature_policies WHERE storage_quota_enabled OR maximum_storage_bytes <> 0"))
            or conn.scalar(sa.text("SELECT count(*) FROM user_limit_overrides WHERE storage_bytes IS NOT NULL"))):
        raise RuntimeError("Clear the storage policy and account overrides before downgrading.")
    with op.batch_alter_table("user_limit_overrides") as table:
        table.drop_constraint("ck_user_storage_bytes", type_="check")
        table.drop_column("storage_bytes")
    with op.batch_alter_table("instance_feature_policies") as table:
        table.drop_constraint("ck_instance_storage_bytes", type_="check")
        table.drop_column("maximum_storage_bytes")
        table.drop_column("storage_quota_enabled")
