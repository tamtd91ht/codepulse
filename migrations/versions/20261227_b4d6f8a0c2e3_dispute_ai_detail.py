"""finding_disputes.ai_detail: the structured part of the AI analysis (docs/specs/36 §3, 11.3)

Revision ID: b4d6f8a0c2e3
Revises: a3c5e7b9d1f2
Create Date: 2026-12-27
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "b4d6f8a0c2e3"
down_revision = "a3c5e7b9d1f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Nullable, no default: an analysis from before this has none and reads as before.
    op.add_column("finding_disputes", sa.Column("ai_detail", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("finding_disputes", "ai_detail")
