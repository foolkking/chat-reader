"""Account parallelism policy, on the existing independently fenced two slots."""
from alembic import op
import sqlalchemy as sa

revision = "20261207_0070"
down_revision = "20261207_0069"
branch_labels = depends_on = None


def upgrade():
    op.add_column("instance_feature_policies", sa.Column("maximum_background_tasks", sa.Integer(), nullable=False, server_default="2"))
    op.add_column("user_limit_overrides", sa.Column("background_tasks", sa.Integer(), nullable=True))


def downgrade():
    db = op.get_bind()
    if (db.scalar(sa.text("SELECT count(*) FROM instance_feature_policies WHERE maximum_background_tasks<>2"))
            or db.scalar(sa.text("SELECT count(*) FROM user_limit_overrides WHERE background_tasks IS NOT NULL"))):
        raise RuntimeError("Restore background parallelism defaults before downgrade; policies are retained.")
    op.drop_column("user_limit_overrides", "background_tasks")
    op.drop_column("instance_feature_policies", "maximum_background_tasks")
