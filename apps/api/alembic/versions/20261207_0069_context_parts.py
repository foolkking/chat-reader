"""Independently leased export parts and administrator-owned decimal MB target."""
from alembic import op
import sqlalchemy as sa

revision = "20261207_0069"
down_revision = "20261206_0068"
branch_labels = depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    unique = next(c for c in inspector.get_unique_constraints("export_artifacts") if c["column_names"] == ["job_id"])
    with op.batch_alter_table("export_artifacts") as batch:
        batch.add_column(sa.Column("part_index", sa.Integer(), nullable=False, server_default="1"))
        batch.drop_constraint(unique["name"], type_="unique")
        batch.create_unique_constraint("uq_export_artifact_job_part", ["job_id", "part_index"])
    op.add_column("instance_feature_policies", sa.Column("maximum_context_part_mb", sa.Integer(), nullable=False, server_default="480"))
    op.add_column("user_limit_overrides", sa.Column("context_part_mb", sa.Integer(), nullable=True))


def downgrade():
    db = op.get_bind()
    if db.execute(sa.text("SELECT count(*) FROM export_artifacts WHERE part_index<>1")).scalar():
        raise RuntimeError("Retain or expire multipart exports before downgrading; their downloads cannot be silently discarded.")
    if (db.execute(sa.text("SELECT count(*) FROM instance_feature_policies WHERE maximum_context_part_mb<>480")).scalar()
            or db.execute(sa.text("SELECT count(*) FROM user_limit_overrides WHERE context_part_mb IS NOT NULL")).scalar()):
        raise RuntimeError("Restore Context part defaults before downgrading; no policy will be silently discarded.")
    with op.batch_alter_table("export_artifacts") as batch:
        batch.drop_constraint("uq_export_artifact_job_part", type_="unique")
        batch.drop_column("part_index")
        batch.create_unique_constraint("export_artifacts_job_id_key", ["job_id"])
    op.drop_column("user_limit_overrides", "context_part_mb")
    op.drop_column("instance_feature_policies", "maximum_context_part_mb")
