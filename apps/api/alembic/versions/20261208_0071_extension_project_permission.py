"""Opt-in project management, scoped to one existing extension device."""
from alembic import op
import sqlalchemy as sa

revision = "20261208_0071"
down_revision = "20261207_0070"
branch_labels = depends_on = None


def upgrade():
    op.add_column("extension_devices", sa.Column("project_management", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    # Older code has no project mutation endpoints. Downgrade removes this optional
    # authority, not the device or user data; re-upgrade starts denied again.
    op.drop_column("extension_devices", "project_management")
