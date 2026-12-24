"""DocStudio: a document says whether a model wrote it (docs/specs/35 §12)

Revision ID: a9c1e3f5b7d8
Revises: f8b0d2e4a6c7
Create Date: 2027-01-01
"""

import sqlalchemy as sa
from alembic import op

revision = "a9c1e3f5b7d8"
down_revision = "f8b0d2e4a6c7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Every document so far was written by a model: the default says so for them.
    op.add_column(
        "biz_docs", sa.Column("by_ai", sa.Boolean(), server_default="true", nullable=False)
    )


def downgrade() -> None:
    op.drop_column("biz_docs", "by_ai")
