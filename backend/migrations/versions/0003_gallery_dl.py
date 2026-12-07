"""Add gallery-dl source metadata to download jobs."""

import sqlalchemy as sa
from alembic import op

revision = "0003_gallery_dl"
down_revision = "0002_identity"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "download_jobs",
        sa.Column("source_type", sa.String(length=24), nullable=True),
    )
    op.add_column("download_jobs", sa.Column("source_url", sa.Text(), nullable=True))
    op.execute("UPDATE download_jobs SET source_type = 'telegram'")
    op.alter_column("download_jobs", "source_type", existing_type=sa.String(length=24), nullable=False)
    op.alter_column("download_jobs", "chat_id", existing_type=sa.String(length=64), nullable=True)
    op.create_check_constraint(
        "ck_download_jobs_source_shape",
        "download_jobs",
        "(source_type = 'telegram' AND chat_id IS NOT NULL AND source_url IS NULL) "
        "OR (source_type = 'gallery_dl' AND chat_id IS NULL AND source_url IS NOT NULL)",
    )


def downgrade():
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM download_jobs WHERE source_type = 'gallery_dl') "
        "THEN RAISE EXCEPTION 'Cannot downgrade while gallery-dl jobs exist; preserve their URLs first'; "
        "END IF; END $$"
    )
    op.drop_constraint("ck_download_jobs_source_shape", "download_jobs", type_="check")
    op.alter_column("download_jobs", "chat_id", existing_type=sa.String(length=64), nullable=False)
    op.drop_column("download_jobs", "source_url")
    op.drop_column("download_jobs", "source_type")
