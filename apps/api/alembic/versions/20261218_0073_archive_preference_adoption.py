"""Require explicit user choice before applying mapped archive preferences."""
from alembic import op
import sqlalchemy as sa


revision = "20261218_0073"
down_revision = "20261215_0072"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "archive_preference_adoptions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(), nullable=False),
        sa.Column("content_digest", sa.String(length=64), nullable=False),
        sa.Column("source_key", sa.String(length=120), nullable=False),
        sa.Column("preference_payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=10), server_default="PENDING", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('PENDING', 'ADOPTED', 'KEPT')",
            name="ck_archive_preference_adoption_status",
        ),
        sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "owner_user_id",
            "content_digest",
            "source_key",
            name="uq_archive_preference_adoptions_source",
        ),
    )
    op.create_index(
        "ix_archive_preference_adoptions_owner_status",
        "archive_preference_adoptions",
        ["owner_user_id", "status", "created_at"],
    )


def downgrade():
    op.drop_index(
        "ix_archive_preference_adoptions_owner_status",
        table_name="archive_preference_adoptions",
    )
    op.drop_table("archive_preference_adoptions")
