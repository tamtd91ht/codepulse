"""project_documents: an optional code, kinds and labels (docs/specs/29 §19, user 2026-12-03).
The code is unique whatever the letter case; a document without one is not held to it.

Revision ID: d9f1b3c5e7a0
Revises: c8e0a2b4d6f9
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d9f1b3c5e7a0"
down_revision: str | None = "c8e0a2b4d6f9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "project_documents"
INDEX = "uq_project_documents_code"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("code", sa.String(), nullable=True))
    for name in ("doc_types", "tags"):
        op.add_column(
            TABLE,
            sa.Column(name, postgresql.JSONB(), server_default="[]", nullable=False),
        )
    op.create_index(INDEX, TABLE, [sa.text("lower(code)")], unique=True)


def downgrade() -> None:
    op.drop_index(INDEX, table_name=TABLE)
    op.drop_column(TABLE, "tags")
    op.drop_column(TABLE, "doc_types")
    op.drop_column(TABLE, "code")
