"""Keep the actual uploaded byte count for sources larger than 2 GiB."""
import sqlalchemy as sa
from alembic import op

revision = "20261130_0066"
down_revision = "20261125_0065"
branch_labels = depends_on = None


def upgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.alter_column("imports", "total_bytes", existing_type=sa.Integer(), type_=sa.BigInteger())


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.alter_column("imports", "total_bytes", existing_type=sa.BigInteger(), type_=sa.Integer())
