"""DocStudio: a document there is already, kept as one of the library (docs/specs/38 §11).

Revision ID: d1f3b5c7e9a8
Revises: c9e1a3b5d7f6
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d1f3b5c7e9a8"
down_revision: str | None = "c9e1a3b5d7f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "biz_docs",
        sa.Column("imported", sa.Boolean(), server_default="false", nullable=False),
    )
    op.add_column("biz_docs", sa.Column("source_version_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        op.f("fk_biz_docs_source_version_id_biz_source_versions"),
        "biz_docs",
        "biz_source_versions",
        ["source_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        op.f("ix_biz_docs_source_version_id"), "biz_docs", ["source_version_id"], unique=False
    )
    op.add_column(
        "biz_sources",
        sa.Column("keep_only", sa.Boolean(), server_default="false", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("biz_sources", "keep_only")
    op.drop_index(op.f("ix_biz_docs_source_version_id"), table_name="biz_docs")
    op.drop_constraint(
        op.f("fk_biz_docs_source_version_id_biz_source_versions"), "biz_docs", type_="foreignkey"
    )
    op.drop_column("biz_docs", "source_version_id")
    op.drop_column("biz_docs", "imported")
