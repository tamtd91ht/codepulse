"""DocStudio: a source keeps the uploaded file and the pictures in it (docs/specs/35 §12.12)

Revision ID: a1b3c5d7e9f2
Revises: e9f1a3b5c7d0
Create Date: 2027-01-07
"""

import sqlalchemy as sa
from alembic import op

revision = "a1b3c5d7e9f2"
down_revision = "e9f1a3b5c7d0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "biz_source_files",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("version_id", sa.Integer(), nullable=False),
        sa.Column("n", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("mime", sa.String(), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.CheckConstraint("n >= 0", name=op.f("ck_biz_source_files_n")),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["biz_source_versions.id"],
            name=op.f("fk_biz_source_files_version_id_biz_source_versions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_biz_source_files")),
        sa.UniqueConstraint("version_id", "n", name=op.f("uq_biz_source_files_version_id_n")),
    )


def downgrade() -> None:
    op.drop_table("biz_source_files")
