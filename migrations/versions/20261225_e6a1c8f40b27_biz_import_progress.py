"""DocStudio: how far an import is (docs/specs/35 §11), written by its worker at each step.

Revision ID: e6a1c8f40b27
Revises: d9e3b5a71c64
Create Date: 2026-12-23
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e6a1c8f40b27"
down_revision: str | None = "d9e3b5a71c64"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("biz_imports", sa.Column("progress", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("biz_imports", "progress")
